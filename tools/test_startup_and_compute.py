"""从未上线状态执行实际 finish_start，覆盖启动恢复与算力减益。"""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import unittest
from unittest.mock import patch
from test_midgame import Country, EFFECTS, TRIGGERS, ROOT
from check_playability import parse, field, walk
from validate_mod import Reporter, ScriptFile, Validator

LEADER_TRAITS = {'DFY_ai_leader_initial', 'DFY_ai_leader_iterated', 'DFY_ai_leader_agi'}
SHORTAGE = {'DFY_compute_shortage', 'DFY_compute_shortage_partial'}


class StartupAndComputeTests(unittest.TestCase):
    def test_paid_capture_failure_refunds_and_recovery_charges_once(self):
        c = Country()
        c.flags.clear()
        c.pp = 50
        c.avatar = False
        c.capture_avatar_success = False
        self.assertTrue(c.take('DFY_start_plan'))
        self.assertEqual(c.pp, 50)
        self.assertEqual(c.events, ['DFY.90'])
        self.assertIn('DFY_start_refunded', c.flags)
        self.assertNotIn('DFY_paid_start', c.flags)
        self.assertNotIn('DFY_online', c.flags)

        c.capture_avatar_success = True
        for insufficient in (49, 49.5):
            c.pp = insufficient
            self.assertFalse(c.take('DFY_recover_reference'))
            c.run(EFFECTS['DFY_recover_start'])
            self.assertEqual(c.pp, insufficient)
            self.assertNotIn('DFY_character', c.variables)
            self.assertNotIn('DFY_online', c.flags)

        c.pp = 50
        self.assertTrue(c.take('DFY_recover_reference'))
        self.assertEqual(c.pp, 0)
        self.assertEqual(c.events, ['DFY.90', 'DFY.1'])
        self.assertTrue(c.avatar)
        self.assertEqual(c.generation_attempts, 1)
        self.assertIn('DFY_online', c.flags)
        self.assertNotIn('DFY_paid_start', c.flags)
        self.assertNotIn('DFY_start_refunded', c.flags)
        self.assertFalse(c.take('DFY_recover_reference'))

    def test_persistent_capture_failure_does_not_duplicate_character_and_stale_ref_regenerates(self):
        # 场景 1：角色已生成但持续捕获失败，重连绝不重复调用 generate_character。
        c = Country()
        c.flags.clear()
        c.pp = 200
        c.avatar = False
        c.capture_avatar_success = False
        self.assertTrue(c.take('DFY_start_plan'))
        self.assertTrue(c.avatar)
        self.assertEqual(c.generation_attempts, 1)
        self.assertEqual(c.pp, 200)
        for _ in range(3):
            self.assertTrue(c.take('DFY_recover_reference'))
            self.assertEqual(c.generation_attempts, 1)
            self.assertEqual(c.pp, 200)
            self.assertNotIn('DFY_online', c.flags)
        c.capture_avatar_success = True
        self.assertTrue(c.take('DFY_recover_reference'))
        self.assertEqual(c.generation_attempts, 1)
        self.assertEqual(c.pp, 150)
        self.assertIn('DFY_online', c.flags)

        # 场景 2：变量残留失效引用且本体不存在，重连必须补建并重新绑定。
        stale = Country()
        stale.flags.clear()
        stale.flags.update({'DFY_created': None, 'DFY_start_refunded': None})
        stale.variables['DFY_character'] = 'stale-ref'
        stale.avatar = False
        stale.pp = 50
        self.assertTrue(stale.take('DFY_recover_reference'))
        self.assertEqual(stale.generation_attempts, 1)
        self.assertTrue(stale.avatar)
        self.assertEqual(stale.variables['DFY_character'], 'display-avatar')
        self.assertEqual(stale.pp, 0)
        self.assertIn('DFY_online', stale.flags)

    def test_missing_avatar_retries_without_charging_on_another_failure(self):
        c = Country()
        c.flags.clear()
        c.avatar = False
        c.generate_character_success = False
        self.assertTrue(c.take('DFY_start_plan'))
        self.assertIn('DFY_created', c.flags)
        self.assertIn('DFY_start_refunded', c.flags)
        self.assertNotIn('DFY_character', c.variables)
        self.assertEqual(c.pp, 500)
        self.assertEqual(c.generation_attempts, 1)

        self.assertTrue(c.take('DFY_recover_reference'))
        self.assertEqual(c.pp, 500)
        self.assertEqual(c.generation_attempts, 2)
        self.assertIn('DFY_start_refunded', c.flags)
        self.assertNotIn('DFY_online', c.flags)

        c.generate_character_success = True
        self.assertTrue(c.take('DFY_recover_reference'))
        self.assertEqual(c.generation_attempts, 3)
        self.assertEqual(c.pp, 450)
        self.assertIn('DFY_online', c.flags)

    def test_debug_failure_and_recovery_have_no_cost(self):
        c = Country()
        c.flags.clear()
        c.pp = 0
        c.avatar = False
        c.debug = True
        c.generate_character_success = False
        self.assertTrue(c.take('DFY_debug_start'))
        self.assertEqual(c.events, ['DFY.90'])
        self.assertNotIn('DFY_online', c.flags)
        self.assertNotIn('DFY_start_refunded', c.flags)
        self.assertNotIn('DFY_paid_start', c.flags)
        self.assertEqual(c.pp, 0)

        c.generate_character_success = True
        self.assertTrue(c.take('DFY_recover_reference'))
        self.assertEqual(c.pp, 0)
        self.assertEqual(c.events, ['DFY.90', 'DFY.1'])
        self.assertIn('DFY_online', c.flags)

    def test_actual_finish_start_from_offline_attaches_growth_modifier(self):
        c = Country()
        c.flags.clear()
        c.variables['DFY_character'] = 'preverified-avatar'
        c.run(EFFECTS['DFY_finish_start'])
        self.assertIn('DFY_online', c.flags)
        self.assertEqual(c.dynamic_modifiers, {'DFY_ai_trait_initial'})
        self.assertFalse(c.leader_traits & LEADER_TRAITS)
        self.assertEqual(c.ideas.keys() & SHORTAGE, {'DFY_compute_shortage'})
        self.assertEqual(c.events, ['DFY.1'])

    def test_finalized_stage_sync_is_idempotent(self):
        c = Country()
        c.flags['DFY_finalized'] = None
        c.ideas['DFY_spirit_3_full'] = None
        self.assertTrue(c.matches(TRIGGERS['DFY_trait_growth_mismatch']))
        c.run(EFFECTS['DFY_sync_trait_growth'])
        self.assertEqual(c.dynamic_modifiers, {'DFY_ai_trait_agi'})
        c.run(EFFECTS['DFY_sync_trait_growth'])
        self.assertEqual(c.dynamic_modifiers, {'DFY_ai_trait_agi'})
        self.assertEqual(c.pp, 500)

    def test_portrait_toggle_preserves_independent_growth(self):
        c = Country()
        c.flags.update({'DFY_finalized': None, 'DFY_display_mode_v1': None})
        c.run(EFFECTS['DFY_sync_trait_growth'])
        c.run(EFFECTS['DFY_switch'])
        c.run(EFFECTS['DFY_sync_trait_growth'])
        self.assertEqual(c.dynamic_modifiers, {'DFY_ai_trait_agi'})
        self.assertFalse(c.matches(TRIGGERS['DFY_trait_growth_mismatch']))
        c.run(EFFECTS['DFY_switch'])
        self.assertEqual(c.dynamic_modifiers, {'DFY_ai_trait_agi'})

    def test_compute_then_hub_resolves_shortage(self):
        c = Country()
        c.flags.pop('DFY_compute_done')
        c.run(EFFECTS['DFY_sync_ai_development'])
        self.assertEqual(c.ideas.keys() & SHORTAGE, {'DFY_compute_shortage'})
        c.flags['DFY_compute_done'] = None
        c.run(EFFECTS['DFY_sync_ai_development'])
        self.assertEqual(c.ideas.keys() & SHORTAGE, {'DFY_compute_shortage_partial'})
        c.flags['DFY_data_done'] = None
        c.run(EFFECTS['DFY_sync_ai_development'])
        self.assertFalse(c.ideas.keys() & SHORTAGE)

    def test_advanced_legacy_does_not_regress_and_v1_has_update_entry(self):
        for stage, value in [('flag', 'DFY_data_done'), ('flag', 'DFY_iteration_done'),
                             ('flag', 'DFY_finalized'), ('idea', 'DFY_spirit_2'),
                             ('idea', 'DFY_spirit_3_full'), ('idea', 'DFY_spirit_3_controlled')]:
            with self.subTest(stage=stage, value=value):
                c = Country()
                c.flags['DFY_ai_development_v1'] = None
                (c.flags if stage == 'flag' else c.ideas)[value] = None
                c.ideas.update({key: None for key in SHORTAGE})
                c.variables.update({'DFY_level': '3', 'DFY_skin': '7'})
                before = dict(c.variables)
                tree = parse((ROOT / 'dfy/common/decisions/dfy_development.txt').read_text(encoding='utf-8'))
                decision = field(field(tree, 'DFY_category'), 'DFY_update_ai_development')
                self.assertTrue(c.matches(field(decision, 'visible')))
                c.run(field(decision, 'complete_effect'))
                self.assertFalse(c.ideas.keys() & SHORTAGE)
                self.assertEqual(c.variables, before)
                self.assertFalse(c.matches(field(decision, 'visible')))

    def test_compute_event_syncs_after_stage_flag(self):
        events = parse((ROOT / 'dfy/events/dfy_events.txt').read_text(encoding='utf-8'))
        for event_id, flag in [('DFY.2', 'DFY_compute_done'), ('DFY.3', 'DFY_data_done')]:
            event = next(e.value for e in events if e.key == 'country_event' and field(e.value, 'id') == event_id)
            option = field(event, 'option')
            stage_index = next(i for i, e in enumerate(option) if e.key == 'set_country_flag' and e.value == flag)
            sync_index = next(i for i, e in enumerate(option) if e.key == 'DFY_sync_ai_development')
            self.assertLess(stage_index, sync_index)

    def test_inline_event_references_use_their_own_ids(self):
        source = '''country_event = { id = DFY.7
            option = { country_event = { id = DFY.6 } news_event = { id = "DFY.8" } }
            option = { country_event = # 行尾注释
                { hidden_effect = { id = DFY.100 } id = DFY.9 } }
            # country_event = { id = DFY.101 }
            log = "news_event = { id = DFY.102 }"
        }'''
        path = 'events/test_inline.txt'
        script = ScriptFile(path, path, source, 'utf-8', source.encode())
        validator = Validator(str(ROOT / 'dfy'), None, Reporter())
        validator._collect_events(script)
        self.assertEqual(validator.event_defs, {'DFY.7': (path, 1)})
        self.assertEqual(validator.event_refs, [('DFY.6', path, 2), ('DFY.8', path, 2), ('DFY.9', path, 3)])

    def test_offline_checks_without_reports(self):
        import check_playability
        import test_mio
        import validate_mod
        # 文件不可能是游戏目录，即使开发机安装了游戏也能强制走离线分支。
        args = ['--game', __file__]
        with patch.object(Path, 'write_text') as write:
            for module in (validate_mod, check_playability, test_mio):
                with self.subTest(module=module.__name__), redirect_stdout(StringIO()) as output:
                    self.assertEqual(module.main(args), 0)
                    self.assertIn('未找到 HOI4', output.getvalue())
            write.assert_not_called()

    def test_gui_windows_must_reference_real_controls(self):
        validator = Validator(str(ROOT / 'dfy'), None, Reporter())
        for path, text in (
            ('interface/example.gui', 'name = "real" text = "missing" # name = "missing"'),
            ('common/scripted_guis/example.txt', 'window_name = "real"\nwindow_name = "missing"'),
        ):
            validator.scripts.append(ScriptFile(path, path, text, 'utf-8', text.encode()))
        validator.check_scripts()
        validator.check_scripted_gui()
        self.assertEqual(validator.rep.count('错误'), 1)
        self.assertIn("'missing'", validator.rep.items[0].msg)

    def test_explicit_game_checks_collisions_and_documented_names(self):
        import validate_mod
        # 用同一个只读目录模拟原版同名文件，CI 无须安装游戏。
        game = validate_mod.find_game_root(ROOT / 'dfy')
        validator = Validator(ROOT / 'dfy', game, Reporter())
        validator.check_vanilla_overwrite()
        self.assertTrue(any(item.path == 'thumbnail.png' and item.level == '错误'
                            for item in validator.rep.items))
        script = 'add_ideaz = test'
        validator.scripts.append(ScriptFile('example.txt', 'example.txt', script, 'utf-8', script.encode()))
        with patch.object(validate_mod, 'load_documented_mechanics', return_value=({'add_ideas'}, set())):
            validator.check_mechanics()
        self.assertTrue(any('add_ideaz' in item.msg and 'add_ideas' in item.msg for item in validator.rep.items))

    def test_release_and_workshop_packaging_guards(self):
        import package_release
        import package_workshop_snapshot

        self.assertIn('test_mio.py', package_release.CHECKS)
        self.assertIn('test_public_repo_hygiene.py', package_release.CHECKS)
        self.assertEqual(package_release.DOCS, ('安装正式版.ps1', 'docs/GAMEPLAY.md', 'docs/MIO_GUIDE.md'))
        self.assertTrue(all((ROOT / path).is_file() for path in package_release.DOCS))
        self.assertFalse(any('.bak' in p.name.casefold() for p in package_release.mod_files()))
        with (
            patch.object(package_workshop_snapshot, 'ROOT', Path(__file__).resolve().parent),
            patch('sys.argv', ['package_workshop_snapshot.py', '--dry-run']),
            patch.object(package_workshop_snapshot, 'mod_files') as collect,
        ):
            with self.assertRaisesRegex(SystemExit, '工坊发布资料.*package_release'):
                package_workshop_snapshot.main()
            collect.assert_not_called()

        for filename in ('上传文件清单_1.2.0.json', '大肥鱼_1.2.0_上传备份.sha256.txt',
                         '大肥鱼_1.2.0_上传备份.zip'):
            with (
                self.subTest(target=filename),
                patch('sys.argv', ['package_workshop_snapshot.py', '--dry-run']),
                patch.object(package_workshop_snapshot, 'checked_version', return_value='1.2.0'),
                patch('package_release.os.path.lexists', side_effect=lambda path: path.name == filename),
                patch.object(package_workshop_snapshot, 'mod_files') as collect,
            ):
                with self.assertRaisesRegex(SystemExit, '输出目标已存在'):
                    package_workshop_snapshot.main()
                collect.assert_not_called()

        for version in ('1.0.0', '1.1.0-rc1', '1.2.0'):
            args = ['package_release.py', '--dry-run']
            if version != '1.2.0':
                args.append('--force')
            with (
                self.subTest(version=version),
                patch('sys.argv', args),
                patch.object(package_release, 'checked_version', return_value=version),
                patch('package_release.os.path.lexists', side_effect=lambda path: path.suffix == '.txt'),
                patch.object(package_release, 'run_checks') as run_checks,
            ):
                with self.assertRaisesRegex(SystemExit, '输出目标已存在'):
                    package_release.main()
                run_checks.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
