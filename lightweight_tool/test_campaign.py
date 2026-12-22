"""Trial-stay campaign: coupon codes, tracking links, unsubscribe and per-country list sheets.

Each test also checks that mail which does not use these features is sent exactly as before.
"""
import json, re, unittest
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch
import app
import test_app as base

TRIAL = 'trial-stay-2026q4'
BODY = 'Dear {{agency_name}} Team,\nYour code: {{coupon_code}}\n{{campaign_link}}\n{{company_address_en}}'


class CampaignTests(unittest.TestCase):
    setUp = base.WorkflowTests.setUp
    tearDown = base.WorkflowTests.tearDown
    reply = base.WorkflowTests.reply
    cloud_contacts = base.WorkflowTests.cloud_contacts

    def trial_batch(self, ids=('SG-007',), body=BODY, activity=TRIAL):
        return app.create_batch({'ids':list(ids),'subject':'Free trial stay for {{agency_name}}','body':body,'activity_id':activity})

    def send(self, batch):
        app.approve_batch(batch['id'],batch['digest'])
        review=app.check_send(batch['id'])
        smtp=base.FakeSMTP();app.send_batch(batch['id'],smtp,pause=0,confirmation=review['digest'])
        return smtp.sent

    def test_each_agency_gets_one_stable_code_per_campaign(self):
        first=self.trial_batch(('SG-007','SG-012'))
        codes={m['contact_id']:m['coupon_code'] for m in first['messages']}
        self.assertTrue(all(re.fullmatch(r'AH11-SG-[A-Z2-9]{5}',code) for code in codes.values()))
        self.assertEqual(len(set(codes.values())),2)
        self.assertIn(codes['SG-007'],first['messages'][0]['body'])
        again=self.trial_batch(('SG-007',))
        self.assertEqual(again['messages'][0]['coupon_code'],codes['SG-007'])
        # Another campaign issues its own code.
        other=self.trial_batch(('SG-007',),body='Code {{coupon_code}}',activity='first-contact')
        self.assertNotEqual(other['messages'][0]['coupon_code'],codes['SG-007'])

    def test_code_link_and_address_are_recorded_and_sent(self):
        batch=self.trial_batch()
        message=batch['messages'][0]
        self.assertIn('utm_campaign=sg_agencytrial_2026q4',message['body'])
        self.assertIn('Osaka 542-0081',message['body'])
        sent,=self.send(batch)
        self.assertEqual(sent['List-Unsubscribe'],'<mailto:'+app.ADDRESS+'?subject=unsubscribe>')
        row=app.log_rows()[0]
        self.assertEqual(row['coupon_code'],message['coupon_code'])
        coupon,=app.coupon_rows()
        self.assertEqual((coupon['code'],coupon['name']),(message['coupon_code'],'Example Travel Agency'))
        self.assertTrue(coupon['first_sent_at'])

    def test_other_mail_is_unchanged(self):
        batch=app.create_batch({'ids':['SG-007'],'subject':'Partnership','body':'Hello {{agency_name}}'})
        self.assertEqual(batch['messages'][0]['coupon_code'],'')
        self.assertEqual(batch['messages'][0]['personal_attachments'],[])
        sent,=self.send(batch)
        self.assertIsNone(sent['List-Unsubscribe'])
        self.assertEqual(app.coupon_rows(),[])
        self.assertEqual(app.log_rows()[0]['coupon_code'],'')

    def test_missing_campaign_link_is_an_error_not_a_blank(self):
        with self.assertRaisesRegex(ValueError,'追踪链接'):
            self.trial_batch(activity='first-contact',body='{{campaign_link}}')

    def test_templates_using_new_variables_can_be_saved(self):
        saved=app.save_template({'name':'Trial','language':'English','subject':'Trial','body':BODY,'activity_id':TRIAL})
        self.assertTrue(saved['id'])

    def test_coupon_files_are_attached_per_recipient_and_checked(self):
        codes={item['agency']:item['code'] for item in app.generate_coupons({'activity_id':TRIAL,'ids':['SG-007','SG-012']})['coupons']}
        with patch.object(app,'COUPON_DIR',app.ROOT/'coupons'):
            app.COUPON_DIR.mkdir()
            (app.COUPON_DIR/(codes['Example Travel Agency']+'.pdf')).write_bytes(b'%PDF one')
            with self.assertRaisesRegex(ValueError,'Example Agency 12'):
                self.trial_batch(('SG-007','SG-012'))
            (app.COUPON_DIR/(codes['Example Agency 12']+'.pdf')).write_bytes(b'%PDF two')
            batch=self.trial_batch(('SG-007','SG-012'))
            sent=self.send(batch)
            attached={msg['To']:[part.get_filename() for part in msg.iter_attachments()] for msg in sent}
            self.assertEqual(attached['partner7@example.com'],['Coupon-'+codes['Example Travel Agency']+'.pdf'])
            self.assertEqual(attached['partner12@example.com'],['Coupon-'+codes['Example Agency 12']+'.pdf'])
            changed=self.trial_batch(('SG-007',));app.approve_batch(changed['id'],changed['digest'])
            (app.COUPON_DIR/(codes['Example Travel Agency']+'.pdf')).write_bytes(b'%PDF edited')
            with self.assertRaisesRegex(ValueError,'已改变'):
                app.send_batch(changed['id'],base.FakeSMTP(),pause=0,confirmation=app.check_send(changed['id'])['digest'])

    def test_preview_shows_each_coupon_and_flags_layout_problems(self):
        codes={item['agency']:item['code'] for item in app.generate_coupons({'activity_id':TRIAL,'ids':['SG-007','SG-012']})['coupons']}
        one,two=codes['Example Travel Agency'],codes['Example Agency 12']
        with patch.object(app,'COUPON_DIR',app.ROOT/'coupons'):
            app.COUPON_DIR.mkdir()
            for code in (one,two):
                (app.COUPON_DIR/(code+'.pdf')).write_bytes(b'%PDF '+code.encode())
            (app.COUPON_DIR/(one+'.jpg')).write_bytes(b'JPEG one')
            (app.COUPON_DIR/(one+'.check.json')).write_text(json.dumps({'agency':'Example Travel Agency','lines':2,'font_size':18,'shrunk':True,'overflow':False}))
            (app.COUPON_DIR/(two+'.check.json')).write_text(json.dumps({'agency':'Old Name','lines':1,'font_size':22,'shrunk':False,'overflow':False}))
            batch=self.trial_batch(('SG-007','SG-012'))
            previews=batch['coupon_previews']
            self.assertTrue(previews[one]['image'])
            self.assertIn('缩小字号',previews[one]['warnings'][0])
            self.assertFalse(previews[two]['image'])
            self.assertIn('不一致',previews[two]['warnings'][0])
            # Preview notes stay out of what gets approved and sent; the email still carries the PDF.
            self.assertNotIn('coupon_previews',json.loads(app.db().execute('SELECT payload FROM batches WHERE id=?',(batch['id'],)).fetchone()['payload']))
            sent=self.send(batch)
            self.assertEqual(sorted(part.get_filename() for msg in sent for part in msg.iter_attachments()),
                             sorted('Coupon-'+code+'.pdf' for code in (one,two)))
            self.assertEqual(app.coupon_preview_file(one),(b'JPEG one','image/jpeg'))
            self.assertEqual(app.coupon_preview_file(two)[1],'application/pdf')
            self.assertIsNone(app.coupon_preview_file('../app'))
        self.assertEqual(app.coupon_preview('',  'X')['warnings'],[])
        long_name=app.coupon_preview('AH11-SG-ZZZZZ','旅行社'*10)
        self.assertIn('超过两行',long_name['warnings'][0])

    def test_generate_coupons_returns_render_jobs(self):
        result=app.generate_coupons({'activity_id':TRIAL,'ids':['SG-007','TEST-20261002-001']})
        self.assertEqual(result['count'],2)
        job=result['jobs'][0]
        self.assertEqual((job['lang'],job['agency']),('en','Example Travel Agency'))
        self.assertTrue(job['out'].endswith(job['code']))

    def test_generate_button_runs_the_coupon_generator_when_present(self):
        generator=app.ROOT.parent/(app.ROOT.name+'-coupon_source')
        (generator/'build').mkdir(parents=True)
        # Stand-in for render.js: writes the PDF, picture and layout check for every job it is given.
        (generator/'render.js').write_text("""const fs=require('fs');const jobs=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
fs.appendFileSync(__dirname+'/runs.log',jobs.length+'\\n');
for(const j of jobs){fs.writeFileSync(j.out+'.pdf','%PDF '+j.code);fs.writeFileSync(j.out+'.jpg','JPEG');
fs.writeFileSync(j.out+'.check.json',JSON.stringify({agency:j.agency,lang:j.lang,lines:j.agency.length>20?2:1,font_size:22,shrunk:false,overflow:false}));}""")
        with patch.object(app,'COUPON_DIR',app.ROOT/'coupons'),patch.dict(app.LOCAL_CONFIG,{'coupon_generator_dir':str(generator)}):
            if not app.node_binary():
                self.skipTest('node not installed')
            result=app.generate_coupons({'activity_id':TRIAL,'ids':['SG-007','SG-012']})
            self.assertEqual((result['rendered']['generated'],result['rendered']['skipped'],result['rendered']['error']),(2,0,''))
            for item in result['coupons']:
                self.assertTrue((app.COUPON_DIR/(item['code']+'.pdf')).is_file())
            self.assertFalse((app.COUPON_DIR/'.jobs.json').exists())
            self.assertEqual([w['agency'] for w in result['rendered']['warnings']],['Example Travel Agency'])
            # Second click: files are current, nothing is rendered again.
            again=app.generate_coupons({'activity_id':TRIAL,'ids':['SG-007','SG-012']})
            self.assertEqual((again['rendered']['generated'],again['rendered']['skipped']),(0,2))
            self.assertEqual((generator/'runs.log').read_text().split(),['2'])
            # The preview then attaches and shows each agency's own coupon.
            batch=self.trial_batch(('SG-007','SG-012'))
            self.assertTrue(all(m['personal_attachments'] for m in batch['messages']))
            self.assertTrue(all(info['image'] for info in batch['coupon_previews'].values()))
        import shutil;shutil.rmtree(generator)

    def test_preview_first_makes_the_missing_coupons(self):
        generator=app.ROOT.parent/(app.ROOT.name+'-coupon_source')
        (generator/'build').mkdir(parents=True)
        (generator/'render.js').write_text("""const fs=require('fs');const jobs=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
for(const j of jobs){fs.writeFileSync(j.out+'.pdf','%PDF '+j.code);fs.writeFileSync(j.out+'.jpg','JPEG');
fs.writeFileSync(j.out+'.check.json',JSON.stringify({agency:j.agency,lang:j.lang,lines:1,font_size:22,shrunk:false,overflow:false}));}""")
        try:
            with patch.object(app,'COUPON_DIR',app.ROOT/'coupons'),patch.dict(app.LOCAL_CONFIG,{'coupon_generator_dir':str(generator)}):
                if not app.node_binary():
                    self.skipTest('node not installed')
                app.COUPON_DIR.mkdir(exist_ok=True)
                # 「生成预览」 clicked before 「生成专属 coupon 码」: the preview makes the coupons itself.
                batch=self.trial_batch(('SG-007','SG-012'))
                self.assertTrue(all(m['personal_attachments'] for m in batch['messages']))
                self.assertTrue(all(info['image'] for info in batch['coupon_previews'].values()))
        finally:
            import shutil;shutil.rmtree(generator)

    def test_generator_error_is_shown_when_a_coupon_is_still_missing(self):
        with patch.object(app,'COUPON_DIR',app.ROOT/'coupons'),\
             patch.object(app,'coupon_renderer',return_value=Path('render.js')),\
             patch.object(app,'render_coupon_files',return_value={'error':'coupon 生成器出错：boom'}):
            app.COUPON_DIR.mkdir(exist_ok=True)
            with self.assertRaisesRegex(ValueError,'boom.*缺少'):
                self.trial_batch(('SG-007',))

    def test_without_generator_the_button_only_returns_the_job_list(self):
        with patch.object(app,'coupon_renderer',return_value=None):
            result=app.generate_coupons({'activity_id':TRIAL,'ids':['SG-007']})
        self.assertNotIn('rendered',result)
        self.assertEqual(len(result['jobs']),1)

    def test_greeting_name_drops_chinese_notes_only_for_trial_outside_chinese_markets(self):
        name=app.greeting_name
        self.assertEqual(name('HX Expeditions（郵輪探險）','美国',TRIAL),'HX Expeditions')
        self.assertEqual(name('H.I.S. Travel (India)（HIS 印度）','印度',TRIAL),'H.I.S. Travel (India)')
        self.assertEqual(name('Kinnichi (近日商事) Travel','菲律宾',TRIAL),'Kinnichi Travel')
        self.assertEqual(name('【只做FIT】 Sunny Tours','澳大利亚',TRIAL),'Sunny Tours')
        self.assertEqual(name('하나투어 (Hana Tour)','韩国',TRIAL),'하나투어 (Hana Tour)')
        # Nothing left but the note, or a Chinese-reading market, or another activity: the name stays as it is.
        self.assertEqual(name('【只做FIT模版】','美国',TRIAL),'【只做FIT模版】')
        self.assertEqual(name('雄獅旅遊（台北）','台湾',TRIAL),'雄獅旅遊（台北）')
        self.assertEqual(name('JTB（日本）','日本',TRIAL),'JTB（日本）')
        self.assertEqual(name('HX Expeditions（郵輪探險）','美国','first-contact'),'HX Expeditions（郵輪探險）')

    def test_trial_mail_and_coupon_use_the_clean_name_but_other_mail_does_not(self):
        rows=[dict(row) for row in app.contacts()]
        for row in rows:
            if row['id']=='SG-007':row['name']='Example Travel Agency（新加坡 FIT）'
        with patch.object(app,'contacts',return_value=rows):
            coupon,=app.generate_coupons({'activity_id':TRIAL,'ids':['SG-007']})['coupons']
            self.assertEqual(coupon['agency'],'Example Travel Agency')
            message,=self.trial_batch()['messages']
            self.assertEqual(message['subject'],'Free trial stay for Example Travel Agency')
            self.assertEqual(message['name'],'Example Travel Agency')
            other,=app.create_batch({'ids':['SG-007'],'subject':'Hi {{agency_name}}','body':'Hello'})['messages']
            self.assertEqual(other['subject'],'Hi Example Travel Agency（新加坡 FIT）')

    def test_test_mailbox_in_a_country_batch_gets_that_countrys_test_coupon(self):
        tester=app.add_contact({'country':'测试','name':'Outlook test','email':'tester@example.com'})
        def batch(country):
            with patch.object(app,'coupon_renderer',return_value=None):
                return app.create_batch({'ids':[tester['id']],'subject':'Free trial stay for {{agency_name}}','body':BODY,
                                         'activity_id':TRIAL,'country':country})['messages'][0]
        thai,again,uae=batch('泰国'),batch('泰国'),batch('阿联酋')
        self.assertEqual(thai['message_type'],'test')
        self.assertIn('th_agencytrial_2026q4',thai['body'])
        self.assertRegex(thai['coupon_code'],r'^AH11-TEST-[A-Z2-9]{5}$')
        self.assertEqual(again['coupon_code'],thai['coupon_code'])
        self.assertNotEqual(uae['coupon_code'],thai['coupon_code'])
        formal=self.trial_batch()['messages'][0]['coupon_code']
        self.assertNotIn(formal,(thai['coupon_code'],uae['coupon_code']))
        jobs=[]
        with patch.object(app,'coupon_renderer',return_value='render.js'),\
             patch.object(app,'render_coupon_files',side_effect=lambda script,j:jobs.extend(j) or {'error':''}):
            app.create_batch({'ids':[tester['id']],'subject':'x','body':BODY,'activity_id':TRIAL,'country':'韩国'})
        self.assertEqual([job['lang'] for job in jobs],['kr'])

    def test_coupon_language_follows_recipient_country(self):
        expected={'台湾':'tw','日本':'jp','泰国':'th','越南':'vn','韩国':'kr','中国':'cn','新加坡':'en','马来西亚':'en',
                  '美国':'en','澳大利亚':'en','菲律宾':'en','印度':'en','阿联酋':'en','加拿大':'en','测试':'en'}
        self.assertEqual({country:app.coupon_language(country) for country in expected},expected)

    def test_unsubscribe_reply_stops_the_mailbox(self):
        sent,=self.send(self.trial_batch())
        message=self.reply(sent,sender='partner7@example.com')
        message.replace_header('Subject','unsubscribe')
        self.assertEqual(app.record_incoming(message.as_bytes()),1)
        contact=next(row for row in app.contacts() if row['id']=='SG-007')
        self.assertEqual((contact['stop_reason'],app.log_rows()[0]['reply_status']),('unsubscribed','退订'))

    def test_reply_quoting_our_footer_is_a_normal_reply(self):
        sent,=self.send(self.trial_batch())
        message=self.reply(sent,sender='partner7@example.com')
        message.set_content('Thanks, please send rates for April.\n\nOn Tue, HIWIN wrote:\n> To unsubscribe reply 退订')
        app.record_incoming(message.as_bytes())
        contact=next(row for row in app.contacts() if row['id']=='SG-007')
        self.assertEqual(contact['stop_reason'],'human_reply')

    def test_campaign_links_match_the_tracking_master(self):
        master=(Path(app.__file__).resolve().parent.parent/'docs'/'tracking-links.md').read_text(encoding='utf-8')
        for country,url in app.CAMPAIGN_LINKS[TRIAL].items():
            with self.subTest(country=country):
                self.assertIn('| '+country+' | '+url+' |',master)
                self.assertRegex(url,r'^https://hiwin-partners\.com/[a-z]{2}/travel-agency-partnership/\?utm_source=email&utm_medium=outreach&utm_campaign=[a-z]+_[a-z]+_?[a-z0-9]*$')


class SourceTests(unittest.TestCase):
    setUp = base.WorkflowTests.setUp
    tearDown = base.WorkflowTests.tearDown
    cloud_contacts = base.WorkflowTests.cloud_contacts
    SOURCES = [{'id':'kr','name':'韩国 · 旅行社','country':'韩国','spreadsheet_id':'A'*30,'sheet':'韩国（主表）','type':'旅行社'},
               {'id':'kr-land','name':'韩国 · 日本地接','country':'韩国','spreadsheet_id':'A'*30,'sheet':'日本地接','type':'日本地接'}]
    MASTER = [{'id':'SG-007','name':'Example Travel Agency','country':'新加坡','email':'partner7@example.com','blocked':False}]

    def bridge(self, sources_result):
        def respond(payload):
            if payload['action']=='contacts':return self.cloud_contacts(self.MASTER)
            self.assertEqual([item['sheet'] for item in payload['sources']],['韩国（主表）','日本地接'])
            return sources_result
        return respond

    def refresh(self, sources_result):
        with patch.dict(app.LOCAL_CONFIG,{'contact_sources':self.SOURCES}),\
             patch.object(app,'sheet_bridge_request',side_effect=self.bridge(sources_result)):
            return app.refresh_sheet_contacts(),app.app_state()

    def test_country_sheets_are_read_next_to_the_master_list(self):
        agencies={'headers':['分级','旅行社／品牌','公开邮箱','官网'],'rows':[
            ['A','Hana Tour','info@hana.example；sales@hana.example（团体）','x'],
            ['B','Same As Master','partner7@example.com',''],
            ['C','No Mail','',''],['C','Bad Mail','see website','']]}
        land={'headers':['名称','邮箱'],'rows':[['Hana Japan','jp@hana.example']]}
        result,state=self.refresh({'ok':True,'sources':[agencies,land]})
        self.assertEqual([(s['id'],s['count'],s['duplicates']) for s in result['sources']],[('kr',3,1),('kr-land',1,0)])
        roster={row['name']:row for row in app.contacts()}
        hana=roster['Hana Tour']
        self.assertEqual((hana['email'],hana['other_emails'],hana['tier'],hana['country']),
                         ('info@hana.example',['sales@hana.example'],'A','韩国'))
        self.assertNotIn('Same As Master',roster)
        self.assertEqual(roster['Example Travel Agency']['id'],'SG-007')
        self.assertEqual(roster['Bad Mail']['email'],'');self.assertTrue(roster['Bad Mail']['email_error'])
        groups={group['id']:group for group in state['contact_groups']}
        self.assertEqual(groups['source-kr']['loaded_count'],3)
        self.assertEqual(groups['source-kr-land']['loaded_count'],1)
        # IDs follow the agency name, so a second refresh keeps the same IDs and history.
        first_id=hana['id']
        self.refresh({'ok':True,'sources':[agencies,land]})
        self.assertEqual(next(row for row in app.contacts() if row['name']=='Hana Tour')['id'],first_id)

    def test_a_failing_sheet_keeps_the_old_list(self):
        before=app.contacts()
        with self.assertRaisesRegex(ValueError,'韩国 · 日本地接'):
            self.refresh({'ok':True,'sources':[{'headers':['名称','邮箱'],'rows':[]},{'error':'找不到分页「日本地接」'}]})
        self.assertEqual(app.contacts(),before)

    def test_country_aliases_match_links_and_codes(self):
        self.assertEqual(app.normalize_country('澳洲'),'澳大利亚')
        self.assertIn(app.normalize_country('澳洲'),app.CAMPAIGN_LINKS[TRIAL])

    def test_without_sources_only_the_master_list_is_read(self):
        calls=[]
        def respond(payload):
            calls.append(payload['action']);return self.cloud_contacts(self.MASTER)
        with patch.object(app,'sheet_bridge_request',side_effect=respond):
            result=app.refresh_sheet_contacts()
        self.assertEqual((calls,result['sources']),(['contacts'],[]))
        self.assertEqual([group['id'] for group in app.app_state()['contact_groups']],['taipei-179'])


if __name__ == '__main__':
    unittest.main()
