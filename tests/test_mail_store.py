"""Offline storage/tenant, receipt and thread invariants (synthetic mail)."""
from concurrent.futures import ThreadPoolExecutor
import tempfile
import unittest
from pathlib import Path

from growthsent_workspace.mail_store import MailStore


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.data=tempfile.TemporaryDirectory()
        self.addCleanup(self.data.cleanup)
        from growthsent_workspace.storage import initialize
        initialize(self.data.name)
        self.s=MailStore(self.data.name)
        for pid,domain in (('p','one.test'),('q','two.test')):
            challenge=self.s.create_domain(pid,domain)
            self.s.verify_domain(pid,domain,challenge['txt_value'])
            self.s.create_mailbox(pid,'sam@'+domain)
        self.s.create_alias('p','hello@one.test','sam@one.test')

    def receive(self,to=('hello@one.test',),key='packet',raw=b'Subject: sample\r\n\r\nbody',**extra):
        return self.s.deliver_inbound(rcpt_to=list(to),delivery_key=key,raw=raw,spam=False,
            envelope_from='visitor@outside.test',parsed=dict({'message_id':'<1@outside.test>',
            'subject':'Ticket','text':'body','from_addr':'visitor@outside.test','attachments':[
                {'filename':'demo.txt','content_type':'text/plain','data':b'ticket'}]},**extra))

    def test_partition_atomicity_and_envelope_visibility(self):
        with self.assertRaises(KeyError): self.receive(('hello@one.test','bad@two.test'))
        self.assertEqual([],self.s.list_messages('p'))
        r=self.receive(('hello@one.test','sam@one.test','sam@two.test'))['messages']
        self.assertEqual(2,len(r))
        item=[x for x in r if x['project_id']=='p'][0]['id']
        self.assertEqual(['hello@one.test','sam@one.test'],self.s.get_message('p',item)['envelope_to'])
        for func in (lambda:self.s.get_message('q',item),lambda:self.s.get_raw('q',item),
                     lambda:self.s.get_attachment('q',item,0),lambda:self.s.update_message('q',item,is_read=True)):
            with self.assertRaises(KeyError): func()
        self.assertEqual(b'ticket',self.s.get_attachment('p',item,0)['data'])

    def test_replay_threads_flags_and_purge(self):
        msg=self.receive()['messages'][0]; id=msg['id']
        self.assertTrue(self.receive()['messages'][0]['duplicate'])
        with self.assertRaises(ValueError): self.receive(raw=b'other')
        self.s.update_message('p',id,folder='archive',is_read=True,starred=True)
        self.assertEqual(1,len(self.s.list_messages('p',folder='archive',q='BODY')))
        self.assertFalse(self.s.list_messages('p',folder='archive',q='%'))
        self.s.save_sent('p','sam@one.test','hello@one.test',['visitor@outside.test'],b'reply',
            {'message_id':'<2@one.test>','in_reply_to':'<1@outside.test>','text':'a reply'},'sent-one')
        thread=self.s.thread_messages('p',msg['thread_id'])
        self.assertEqual(['archive','sent'],[s['folder'] for s in thread])
        with self.assertRaises(KeyError): self.s.thread_messages('q',msg['thread_id'])
        with self.assertRaises(ValueError): self.s.purge_message('p',id)
        self.s.delete_message('p',id); self.s.delete_message('p',id)
        self.assertEqual(self.s.get_message('p',id)['folder'],'trash')
        self.s.purge_message('p',id)
        self.assertTrue(self.receive()['messages'][0]['duplicate'])
        with self.assertRaises(KeyError): self.s.get_raw('p',id)
        self.assertEqual(1,len(self.s.thread_messages('p',msg['thread_id'])))

    def test_domains_do_not_self_verify(self):
        d=self.s.create_domain('p','fresh.test')
        other=self.s.create_domain('q','fresh.test')
        self.assertNotEqual(d['txt_value'],other['txt_value'])
        with self.assertRaises(ValueError): self.s.verify_domain('p','fresh.test',other['txt_value'])
        with self.assertRaises(ValueError): self.s.create_mailbox('p','hello@fresh.test')
        self.s.verify_domain('q','fresh.test',other['txt_value'])
        with self.assertRaises(ValueError): self.s.verify_domain('p','fresh.test',d['txt_value'])
        with self.assertRaises(KeyError): self.s.create_alias('p','team@one.test','sam@two.test')
        with self.assertRaises(KeyError): self.s.disable_alias('q','hello@one.test')
        self.s.disable_alias('p','hello@one.test')
        self.assertIsNone(self.s.resolve('hello@one.test'))
        self.assertTrue(self.s.resolve('sam@one.test'))

    def test_restart_and_concurrent_dedup(self):
        with ThreadPoolExecutor(max_workers=4) as ex:
            replies=list(ex.map(lambda _:self.receive(),range(8)))
        self.assertEqual(1,sum(not r['messages'][0]['duplicate'] for r in replies))
        s=MailStore(Path(self.data.name))
        self.assertEqual(1,len(s.list_messages('p')))
        self.assertEqual(s.resolve('hello@one.test')['mailbox'],'sam@one.test')

    def test_draft_edit_atomic_and_scoped(self):
        p={'from_addr':'hello@one.test','to':['Lee@outside.test'],'subject':'first','text':'one'}
        draft=self.s.save_draft('p','sam@one.test',p)
        with self.assertRaises(KeyError): self.s.save_draft('q','sam@two.test',{'subject':'changed'},draft['id'])
        with self.assertRaises(ValueError): self.s.save_draft('p','sam@one.test',dict(p,to=['bad']),draft['id'])
        saved=self.s.save_draft('p','sam@one.test',dict(p,text='saved'),draft['id'])
        self.assertEqual(self.s.draft_for_send('p',draft['id'])['text'],'saved')
        self.assertEqual(saved['to'],['Lee@outside.test'])
        self.assertEqual(draft['id'],saved['id'])
        self.assertEqual(draft['created_at'],saved['created_at'])
        self.assertIn(b'saved',self.s.get_raw('p',draft['id']))
        with self.assertRaises(ValueError): self.s.update_message('p',draft['id'],folder='sent')
        self.assertEqual(1,len(self.s.list_messages('p',folder='drafts')))

    def test_folder_counts_transitions_isolation_and_outbox(self):
        from growthsent_workspace import mail_outbound
        keys=('inbox','sent','drafts','archive','spam','trash')
        zero={k:{'total':0,'unread':0} for k in keys}
        self.assertEqual(tuple(self.s.folder_counts('p').keys()),keys)
        self.assertEqual(self.s.folder_counts('p'),zero)
        self.assertEqual(self.s.folder_counts('q'),zero)
        inbound=self.receive(key='cnt-in')['messages'][0]['id']
        self.s.deliver_inbound(rcpt_to=['sam@one.test'],delivery_key='cnt-spam',raw=b'Subject: spam\r\n\r\nbody',
            spam=True,envelope_from='spammer@outside.test',parsed={'subject':'Spam','text':'spam'})
        self.s.save_draft('p','sam@one.test',{'from_addr':'sam@one.test','to':['a@outside.test'],'subject':'Draft','text':'d'})
        self.s.save_sent('p','sam@one.test','sam@one.test',['a@outside.test'],b'sent',{'subject':'Sent','text':'s'},'cnt-sent')
        mail_outbound.submit(self.s,'p',from_address='sam@one.test',to=['a@outside.test'],subject='Queued',body='q',idempotency_key='cnt-q1')
        counts=self.s.folder_counts('p')
        self.assertNotIn('outbox',counts)
        self.assertEqual(counts,{'inbox':{'total':1,'unread':1},'sent':{'total':1,'unread':0},
                                 'drafts':{'total':1,'unread':0},'archive':{'total':0,'unread':0},
                                 'spam':{'total':1,'unread':1},'trash':{'total':0,'unread':0}})
        self.assertEqual(self.s.folder_counts('q'),zero)
        self.s.update_message('p',inbound,is_read=True)
        self.assertEqual(self.s.folder_counts('p')['inbox'],{'total':1,'unread':0})
        self.s.update_message('p',inbound,is_read=False)
        self.assertEqual(self.s.folder_counts('p')['inbox'],{'total':1,'unread':1})
        self.s.update_message('p',inbound,folder='archive')
        c=self.s.folder_counts('p')
        self.assertEqual((c['inbox'],c['archive']),({'total':0,'unread':0},{'total':1,'unread':1}))
        self.s.delete_message('p',inbound)
        c=self.s.folder_counts('p')
        self.assertEqual((c['archive'],c['trash']),({'total':0,'unread':0},{'total':1,'unread':1}))
        self.s.update_message('p',inbound,folder='inbox')
        c=self.s.folder_counts('p')
        self.assertEqual((c['trash'],c['inbox']),({'total':0,'unread':0},{'total':1,'unread':1}))
        self.s.delete_message('p',inbound)
        self.s.purge_message('p',inbound)
        self.assertEqual(self.s.folder_counts('p')['trash'],{'total':0,'unread':0})
        # Unexpected legacy folder string is ignored rather than exposed.
        with self.s._db(True) as db:
            db.execute("INSERT INTO mail_messages VALUES('legacy1','p','sam@one.test','inbound','custom_legacy',0,0,'2026-01-01','2026-01-01','t1','s','f@x.test','b','{}',X'61',1)")
        self.assertEqual(tuple(self.s.folder_counts('p').keys()),keys)

if __name__=='__main__': unittest.main()
