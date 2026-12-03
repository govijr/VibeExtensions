import json
import threading
import unittest
from unittest.mock import patch
import server

SHA = 'a' * 40
class Actions(unittest.TestCase):
    def setUp(self):
        self.patch = patch.object(server, 'api')
        self.api = self.patch.start()
        self.addCleanup(self.patch.stop)
        self.base = dict(kind='prs', repo='example/desk', number=7, sha=SHA)
        self.api.return_value = {'number':7, 'html_url':'https://github.com/example/desk/pull/7'}

    def test_creation_payloads(self):
        for action, endpoint in [('create_pr','pulls'), ('create_issue','issues')]:
            server.mutate(dict(action=action, repo='example/desk', title='New feature', body='Description', head='user:feature', base='main', draft=True))
            path, method, payload = self.api.call_args.args
            self.assertEqual((path,method), ('repos/example/desk/'+endpoint,'POST'))
            self.assertEqual(payload['title'], 'New feature')
            if action == 'create_pr': self.assertEqual((payload['head'],payload['base'],payload['draft']), ('user:feature','main',True))
            else: self.assertNotIn('head',payload)

    def test_comment_keeps_markdown_and_no_shell_interpolation(self):
        body = 'hello `code` $(touch /tmp/never)\nsecond line'
        server.mutate(dict(self.base, action='comment', body=body))
        self.assertEqual(self.api.call_args.args, ('repos/example/desk/issues/7/comments','POST',{'body':body}))

    def test_empty_comment_and_invalid_repo_rejected(self):
        for params in [dict(self.base,action='comment',body=' '),dict(self.base,action='comment',body=4),dict(self.base,action='comment',repo='a/b/../../x',body='x')]:
            with self.assertRaises(ValueError): server.mutate(params)
        self.api.assert_not_called()

    def test_merge_is_bound_to_commit_and_method(self):
        for method in ['merge','squash','rebase']:
            self.api.side_effect = [{'state':'open','head':{'sha':SHA}}, {'merged':True}]
            server.mutate(dict(self.base,action='merge',method=method))
            self.assertEqual(self.api.call_args.args, ('repos/example/desk/pulls/7/merge','PUT',{'sha':SHA,'merge_method':method}))

    def test_stale_commit_never_mutates(self):
        for action in ['merge','review']:
            self.api.reset_mock(); self.api.return_value = {'state':'open','head':{'sha':'b'*40}}
            with self.assertRaisesRegex(ValueError,'New commits'): server.mutate(dict(self.base,action=action,event='APPROVE'))
            self.assertEqual(self.api.call_count,1)
            self.assertEqual(len(self.api.call_args.args),1)

    def test_closed_draft_failed_merge_are_reported(self):
        for response in [{'state':'closed','head':{'sha':SHA}}, {'state':'open','draft':True,'head':{'sha':SHA}}]:
            self.api.return_value=response
            with self.assertRaises(ValueError): server.mutate(dict(self.base,action='merge'))
        self.api.side_effect=[{'state':'open','head':{'sha':SHA}},{'merged':False,'message':'Required checks failed'}]
        with self.assertRaisesRegex(ValueError,'Required checks failed'): server.mutate(dict(self.base,action='merge'))

    def test_reviews_and_request_changes_require_body(self):
        for event in ['APPROVE','REQUEST_CHANGES','COMMENT']:
            self.api.side_effect=[{'state':'open','head':{'sha':SHA}},{}]
            server.mutate(dict(self.base,action='review',event=event,body='Review text'))
            self.assertEqual(self.api.call_args.args[2], {'event':event,'body':'Review text','commit_id':SHA})
        self.api.side_effect=None; self.api.return_value={'state':'open','head':{'sha':SHA}}
        with self.assertRaises(ValueError): server.mutate(dict(self.base,action='review',event='REQUEST_CHANGES',body=''))

    def test_request_review_edit_and_state_changes(self):
        server.mutate(dict(self.base,action='request_review',reviewers='alice, bob'))
        self.assertEqual(self.api.call_args.args[2],{'reviewers':['alice','bob']})
        for action,state in [('close','closed'),('reopen','open')]:
            server.mutate(dict(self.base,action=action))
            self.assertEqual(self.api.call_args.args[1:],('PATCH',{'state':state}))
        server.mutate(dict(self.base,action='edit',title='Updated',body='Body'))
        self.assertEqual(self.api.call_args.args[2],{'title':'Updated','body':'Body'})

    def test_success_invalidates_lists_and_details(self):
        server.LISTS.get('old',lambda:1); server.DETAILS.get('old',lambda:1)
        server.mutate(dict(self.base,action='comment',body='Hello'))
        self.assertFalse(server.LISTS.values); self.assertFalse(server.DETAILS.values)

    def test_inflight_read_cannot_restore_stale_cache_after_write(self):
        cache=server.Cache(120); started=threading.Event(); release=threading.Event()
        def loader(): started.set(); release.wait(2); return 'old'
        task=threading.Thread(target=lambda:cache.get('key',loader)); task.start(); started.wait(2)
        cache.clear(); cache.get('key',lambda:'new'); release.set(); task.join()
        self.assertEqual(cache.get('key',lambda:'bad'),'new')

    @patch.object(server.subprocess,'run')
    def test_api_sends_json_stdin(self, run):
        # Test the transport independently of the mutation stub.
        self.patch.stop()
        run.return_value.returncode=0; run.return_value.stdout='{"number":7}'
        body='literal $(do-not-run)\n"quoted"'
        server.api('repos/example/desk/issues','POST',{'body':body})
        self.assertEqual(json.loads(run.call_args.kwargs['input']),{'body':body})
        self.assertNotIn(body,run.call_args.args[0])


class SearchPagination(unittest.TestCase):
    @patch.object(server,'repositories',return_value=['example/desk'])
    @patch.object(server,'gh')
    def test_large_lists_use_graphql_cursor_pagination(self,gh,repos):
        def page(start,count,more):
            return json.dumps({'data':{'search':{'nodes':[{'__typename':'PullRequest','number':n,'repository':{'nameWithOwner':'example/desk'},'labels':{'nodes':[]}} for n in range(start,start+count)],'pageInfo':{'hasNextPage':more,'endCursor':'next' if more else None}}}})
        gh.side_effect=[page(1,100,True),page(101,50,False)]
        data=server.search_items('prs','open','',150,False)
        self.assertEqual(len(data['items']),150)
        self.assertIn('after=next',gh.call_args.args)
        self.assertIn('count=50',gh.call_args.args)
        self.assertEqual(gh.call_count,2)

    @patch.object(server,'repositories',return_value=['example/desk'])
    @patch.object(server,'gh',return_value='{"errors":[{"message":"Quota exhausted"}]}')
    def test_graphql_errors_are_visible(self,gh,repos):
        with self.assertRaisesRegex(ValueError,'Quota exhausted'):
            server.search_items('prs','open','',30,False)

if __name__=='__main__': unittest.main()
