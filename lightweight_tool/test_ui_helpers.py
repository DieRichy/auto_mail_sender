"""Server helpers behind the 2026-12 UI changes: live preview and the 内部 label.

Both are read-only or display-only: they must not create batches or coupon codes,
and must not change who can be sent to.
"""
import unittest
import app
import test_app as base
from test_campaign import TRIAL, BODY


class UiHelperTests(unittest.TestCase):
    setUp = base.WorkflowTests.setUp
    tearDown = base.WorkflowTests.tearDown

    def counts(self):
        with app.db() as c:
            return (c.execute('SELECT COUNT(*) FROM batches').fetchone()[0],
                    c.execute('SELECT COUNT(*) FROM coupons').fetchone()[0])

    def test_live_preview_renders_without_creating_batch_or_coupon(self):
        before=self.counts()
        result=app.render_preview({'ids':['SG-007'],'subject':'Trial for {{agency_name}}','body':BODY,'activity_id':TRIAL})
        self.assertEqual(result['contact_name'],'Example Travel Agency')
        self.assertEqual(result['subject'],'Trial for Example Travel Agency')
        text=' '.join(part.get('text','') for part in result['body_sections'])
        self.assertIn(app.COUPON_PLACEHOLDER,text)
        self.assertIn('utm_campaign=sg_agencytrial_2026q4',text)
        self.assertTrue(result['placeholder_coupon'])
        self.assertEqual(self.counts(),before)

    def test_live_preview_reuses_existing_code(self):
        batch=app.create_batch({'ids':['SG-007'],'subject':'s','body':'Code {{coupon_code}}','activity_id':TRIAL})
        code=batch['messages'][0]['coupon_code']
        result=app.render_preview({'ids':['SG-007'],'subject':'s','body':'Code {{coupon_code}}','activity_id':TRIAL})
        self.assertIn(code,' '.join(part.get('text','') for part in result['body_sections']))
        self.assertFalse(result['placeholder_coupon'])

    def test_live_preview_reports_problems_instead_of_raising(self):
        result=app.render_preview({'ids':['SG-007'],'subject':'s','body':'Hi {{unknown}}'})
        self.assertIn('未替换变量',result['error'])
        self.assertEqual(app.render_preview({'subject':'','body':''})['body_sections'],[])

    def test_live_preview_without_selection_uses_a_sample(self):
        result=app.render_preview({'subject':'Hi {{agency_name}}','body':'Hello'})
        self.assertTrue(result['contact_name'])
        self.assertNotIn('error',result)

    def test_internal_label_is_display_only(self):
        contact=next(row for row in app.contacts() if row['id']=='SG-007')
        self.assertFalse(contact['internal'])
        app.set_internal({'email':contact['email'].upper(),'internal':True})
        contact=next(row for row in app.contacts() if row['id']=='SG-007')
        self.assertTrue(contact['internal'])
        self.assertEqual(contact['entity_type'],'internal')
        self.assertFalse(contact['blocked'])
        # Sending is unchanged: still a normal formal message.
        batch=app.create_batch({'ids':['SG-007'],'subject':'Partnership','body':'Hello {{agency_name}}'})
        self.assertEqual(batch['messages'][0]['message_type'],'formal')
        app.set_internal({'email':contact['email'],'internal':False})
        self.assertFalse(next(row for row in app.contacts() if row['id']=='SG-007')['internal'])
        with self.assertRaises(ValueError):
            app.set_internal({'email':'not-an-email','internal':True})


if __name__ == '__main__':
    unittest.main()
