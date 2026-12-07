import unittest
from copy import deepcopy

import fc2_monitor as m


class PreviewSourceTests(unittest.TestCase):
    legacy = 'https://fourhoi.com/fc2-ppv-8000001/preview.mp4'

    def item(self, **values):
        return dict(code='FC2-PPV-8000001', code_num='8000001', **values)

    def test_existing_official_rows_regain_the_original_provider_without_crawling(self):
        item = self.item(preview='https://storage1.contents.fc2.com/current.mp4', preview_source='FC2公式')
        public = m.catalog_payload([item], 'test')['items'][0]
        self.assertEqual(public['preview'], self.legacy)
        self.assertEqual(public['preview_fallbacks'], [item['preview']])
        self.assertNotIn('preview_fallbacks', item, 'Building does not mutate crawler data')

    def test_public_preview_preserves_order_within_each_host_group(self):
        official = 'https://storage1.contents.fc2.com/current.mp4'
        older_official = 'https://vip-videoprem1.fc2.com/previous.mp4'
        other_fourhoi = 'https://fourhoi.com/alternate.mp4'
        for fallbacks, expected in (
            ([older_official, self.legacy], [self.legacy, official, older_official]),
            ([other_fourhoi, self.legacy], [other_fourhoi, self.legacy, official]),
        ):
            with self.subTest(fallbacks=fallbacks):
                item = self.item(preview=official, preview_source='FC2公式', preview_fallbacks=fallbacks)
                original = deepcopy(item)
                self.assertEqual(m.preview_source_urls(item), [official, *fallbacks])
                public = m.public_item(item)
                self.assertEqual([public['preview'], *public['preview_fallbacks']], expected)
                self.assertEqual(item, original)

    def test_public_preview_preserves_single_host_groups_and_empty_candidates(self):
        for candidates in (
            ['https://fourhoi.com/a.mp4', 'https://fourhoi.com/b.mp4'],
            ['https://storage1.contents.fc2.com/a.mp4', 'https://vip-videoprem1.fc2.com/b.mp4'],
            [],
        ):
            with self.subTest(candidates=candidates):
                # A five-digit code keeps this fixture free of synthesized candidates.
                item = dict(code_num='12345', preview=candidates[0] if candidates else '',
                            preview_fallbacks=candidates[1:])
                original = deepcopy(item)
                public = m.public_item(item)
                self.assertEqual(public['preview'], original['preview'])
                self.assertEqual(public['preview_fallbacks'], original['preview_fallbacks'])
                self.assertEqual(item, original)

    def test_new_sample_retains_previous_url_and_original_provider(self):
        item = self.item(preview='https://storage1.contents.fc2.com/previous.mp4')
        m.apply_fc2_sample_result(item, {'preview': 'https://storage1.contents.fc2.com/current.mp4'}, 100)
        self.assertEqual(item['preview_fallbacks'], ['https://storage1.contents.fc2.com/previous.mp4', self.legacy])
        m.apply_fc2_sample_result(item, {'preview': 'https://storage1.contents.fc2.com/newest.mp4'}, 200)
        self.assertEqual(m.preview_source_urls(item), [
            'https://storage1.contents.fc2.com/newest.mp4', 'https://storage1.contents.fc2.com/current.mp4', self.legacy])

    def test_failed_metadata_refresh_does_not_discard_alternatives(self):
        item = self.item(preview='https://storage1.contents.fc2.com/current.mp4',
                         preview_fallbacks=['https://storage1.contents.fc2.com/previous.mp4'])
        m.apply_fc2_sample_result(item, None, 100)
        self.assertEqual(item['preview'], 'https://storage1.contents.fc2.com/current.mp4')
        self.assertEqual(item['preview_fallbacks'], ['https://storage1.contents.fc2.com/previous.mp4'])

    def test_duplicates_malformed_urls_and_credentials_are_excluded(self):
        item = self.item(preview='https://storage1.contents.fc2.com/current.mp4', preview_fallbacks=[
            None, 2, {}, 'javascript:alert(1)', 'data:video/mp4,test', '/relative.mp4',
            'https://user:secret@storage1.contents.fc2.com/private.mp4', 'https://[',
            'https://storage1.contents.fc2.com/current.mp4', self.legacy, self.legacy])
        self.assertEqual(m.preview_source_urls(item), [item['preview'], self.legacy])

    def test_malformed_list_is_not_iterated_as_characters(self):
        self.assertEqual(m.preview_source_urls(self.item(preview_fallbacks='https://storage1.contents.fc2.com/a.mp4')),
                         [self.legacy])

    def test_invalid_product_number_does_not_generate_a_provider_url(self):
        self.assertEqual(m.preview_source_urls({'code_num': '../other', 'preview': ''}), [])

    def test_current_legacy_source_is_not_duplicated(self):
        self.assertEqual(m.preview_source_urls(self.item(preview=self.legacy)), [self.legacy])


if __name__ == '__main__':
    unittest.main()
