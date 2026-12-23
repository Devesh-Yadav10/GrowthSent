"""Local HTTP acceptance test. Only use a disposable GrowthSent workspace."""
import argparse, getpass, json, re, secrets, uuid
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
import httpx

FRONT='http://127.0.0.1:3000'
DESK='http://127.0.0.1:8011'
class Tags(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.tags=[]
    def handle_starttag(self,tag,attrs):
        self.tags.append((tag,dict(attrs)))
def tags(html):
    parser=Tags();parser.feed(html);return parser.tags

def check(email,password,project_id):
    assert re.fullmatch(r'[a-f0-9-]{32,36}',project_id)
    marker=secrets.token_hex(3)
    with httpx.Client(timeout=60,trust_env=False) as guest, httpx.Client(base_url=DESK,timeout=15,trust_env=False,headers={'origin':DESK}) as owner:
        landing=guest.get(FRONT+'/#bom-sandbox');landing.raise_for_status()
        html=landing.text
        assert 'id="bom-sandbox"' in html and 'IoT sensor board' in html
        page_tags=tags(html); widget_sources=[a['src'] for t,a in page_tags if t=='script' and a.get('data-growthsent')=='1']
        assert widget_sources==[DESK+'/p/'+project_id+'/embed.js']
        # Same guest payload as the real sample picker; no upload, save, email, AI or supplier calls.
        bom=next(a['placeholder'] for t,a in page_tags if t=='textarea' and a.get('id')=='bom-input')
        res=guest.post(FRONT+'/api/bom',json={'raw':bom,'filename':'IoT sensor board.csv','uploadId':str(uuid.uuid4()),'save':False})
        res.raise_for_status()
        events=[json.loads(line[6:]) for line in res.text.splitlines() if line.startswith('data: ')]
        assert sum(item['type']=='line_item_result' for item in events)==3
        assert events[-1]['type']=='complete' and events[-1]['unchecked']==3 and events[-1]['saved'] is False
        print("PASS: Next SSR rendered the guest BOM sandbox + installed script; the true BOM API parsed three built-in sample rows without provider keys or persistence.")
        script=guest.get(widget_sources[0]);script.raise_for_status();assert 'iframe' in script.text
        frame=guest.get(urljoin(widget_sources[0],'widget'),params={'space':'general','spaces':'general,bugs','path':'/'})
        frame.raise_for_status(); assert 'createForm' in frame.text and FRONT in frame.headers['content-security-policy']
        requests=urljoin(str(frame.url),'api/requests')
        subject='Sample BOM help '+marker; note='I tried the sample IoT sensor board. What does Not Checked mean?'
        ticket=guest.post(requests,json={'space':'bugs','subject':subject,'name':'QA guest','body':note,'source_path':'/'});ticket.raise_for_status()
        data=ticket.json(); tid=data['thread']['id']; conversation=requests+'/'+tid
        credentials={'Authorization':'Bearer '+data.pop('access_token')}
        assert guest.get(conversation).status_code==404
        assert guest.get(DESK+'/api/workspace/projects/'+project_id+'/threads').status_code==401
        sess=owner.post('/api/workspace/login',json={'email':email,'password':password});sess.raise_for_status()
        path='/api/workspace/projects/'+project_id+'/threads'
        rows=owner.get(path,params={'space':'bugs','q':subject});rows.raise_for_status()
        assert tid in [t['id'] for t in rows.json()['threads']]
        assert 'GrowthSent' in owner.get('/').text
        reply='Not Checked means this staging workspace skipped supplier lookup. Your sample parsed successfully.'
        sent=owner.post(path+'/'+tid+'/replies',json={'body':reply});sent.raise_for_status()
        with httpx.Client(trust_env=False) as returning_guest:
            reopened=returning_guest.get(conversation,headers=credentials);reopened.raise_for_status()
            assert reopened.json()['messages'][-1]['body']==reply
        print("PASS: real widget/frame served; synthetic Bugs thread reached the selected project's dashboard API; signed-in founder replied; new guest session reopened with its private credential, whereas no credential could not read it.")
        print("HTTP acceptance, not browser automation. No real visitors, provider keys, email, or live deployments.")

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('project_id');p.add_argument('email');opts=p.parse_args()
    check(opts.email,getpass.getpass('Temporary local QA founder password: '),opts.project_id)
