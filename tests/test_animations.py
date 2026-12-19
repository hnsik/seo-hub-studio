from tempfile import TemporaryDirectory
from unittest import TestCase

from animations import clean_animation, list_presets, save_preset
from app import make_server
from backup import make_backup, restore_backup
from presets import block, project
from render import mobile_performance, site_files


class AnimationTests(TestCase):
    def test_strictly_validates_motion_parameters(self):
        for invalid in ({'effect': 'fade;display:none'}, {'effect': 'fade', 'delay': True},
                        {'effect': 'float', 'repeat': 100}, {'effect': 'glow', 'trigger': 'click()'},
                        {'effect': 'slide', 'direction': 'left;position:fixed'},
                        {'effect': 'pulse', 'easing': 'url(https://example.com)'}):
            with self.subTest(profile=invalid), self.assertRaises(ValueError):
                clean_animation(invalid)
        self.assertEqual(clean_animation({'effect': 'pulse'})['duration'], 900)

    def test_presets_and_motion_zip_survive_restart_and_backup(self):
        with TemporaryDirectory() as directory:
            with make_server(directory) as server:
                move = clean_animation({'effect': 'slide', 'trigger': 'scroll', 'amplitude': 36})
                with server.store.connect() as db:
                    local = save_preset(db, {'name': ' Slide ', 'animation': move})
                subject = block('text', 'Subject', 'Text')
                subject['layout'] = {'mobile': {'animation': move, 'opacity': 80}}
                saved = server.store.create(project('Motion', '', '#112233', '#6644aa', [subject]))
                archive = make_backup(saved, server.store.assets)
            with make_server(directory) as server:
                with server.store.connect() as db:
                    self.assertEqual(list_presets(db), [local])
                restored = restore_backup(archive, server.store)
                self.assertEqual(restored['blocks'], saved['blocks'])
                files = site_files(restored, server.store.assets)
                self.assertIn('site-motion.js', files)
                self.assertIn(b'--studio-base-opacity:0.800', files['index.html'])
                self.assertIn(b'data-motion-watch', files['index.html'])
                self.assertIn('site-motion.js', [item['name'] for item in mobile_performance(restored, server.store.assets)['resources']])
                restored['blocks'][0]['layout']['mobile']['calm'] = True
                self.assertNotIn('site-motion.js', site_files(restored, server.store.assets))
