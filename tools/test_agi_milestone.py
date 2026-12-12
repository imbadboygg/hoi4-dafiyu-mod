"""AGI里程碑生命周期回归；状态模型不能替代游戏界面实测。"""
import unittest
from test_midgame import Country, EFFECTS, ROOT
from check_playability import parse, field, walk
from validate_mod import Reporter, check_dds

IDEA = 'DFY_open_source_victory'


class AGIMilestoneTests(unittest.TestCase):
    def test_both_final_routes_award_before_epilogue_and_only_once(self):
        for route in ('full', 'controlled'):
            with self.subTest(route=route):
                c = Country()
                c.ideas['DFY_spirit_2'] = None
                c.run(EFFECTS['DFY_finish_' + route])
                self.assertIn(IDEA, c.ideas)
                self.assertIn('DFY_agi_first_country', c.flags)
                self.assertNotIn('DFY_agi_super_visible', c.flags)
                c.run(EFFECTS['DFY_finish_' + route])
                self.assertEqual(len(c.events), 1)
                epilogues = parse((ROOT / 'dfy/events/dfy_growth_events.txt').read_text(encoding='utf-8'))
                event_id = 'DFY.211' if route == 'full' else 'DFY.212'
                event = next(e.value for e in epilogues if e.key == 'country_event' and field(e.value, 'id') == event_id)
                self.assertEqual(field(field(event, 'option'), 'DFY_show_agi_super_event'), 'yes')
                self.assertEqual(c.pp, 500)

    def test_replay_and_close_have_no_reward_or_progress_changes(self):
        c = Country()
        c.flags['DFY_finalized'] = None
        c.run(EFFECTS['DFY_sync_trait_growth'])
        c.run(EFFECTS['DFY_register_agi_breakthrough'])
        before = dict(c.ideas), dict(c.variables), set(c.global_flags), c.pp, set(c.leader_traits),set(c.dynamic_modifiers)
        for _ in range(3):
            c.run(EFFECTS['DFY_show_agi_super_event'])
            self.assertIn('DFY_agi_super_visible', c.flags)
            c.run(EFFECTS['DFY_close_agi_super_event'])
            self.assertNotIn('DFY_agi_super_visible', c.flags)
        self.assertEqual(before, (c.ideas, c.variables, c.global_flags, c.pp, c.leader_traits,c.dynamic_modifiers))
        self.assertEqual(c.dynamic_modifiers, {'DFY_ai_trait_agi'})
        self.assertFalse(c.leader_traits)

    def test_global_first_cannot_be_claimed_by_second_human(self):
        first, second = Country(), Country()
        second.global_flags = first.global_flags
        for c in (first, second):
            c.flags['DFY_finalized'] = None
            c.run(EFFECTS['DFY_register_agi_breakthrough'])
            c.run(EFFECTS['DFY_show_agi_super_event'])
        self.assertIn(IDEA, first.ideas)
        self.assertIn('DFY_agi_super_visible', first.flags)
        self.assertNotIn(IDEA, second.ideas)
        self.assertNotIn('DFY_agi_super_visible', second.flags)

    def test_legacy_final_save_can_claim_and_missing_idea_can_be_repaired(self):
        for spirit in ('DFY_spirit_3_full', 'DFY_spirit_3_controlled'):
            c = Country()
            c.ideas[spirit] = None
            c.variables.update({'DFY_level': '3', 'DFY_skin': '7'})
            before = dict(c.variables)
            c.run(EFFECTS['DFY_register_agi_breakthrough'])
            self.assertIn(IDEA, c.ideas)
            c.ideas.pop(IDEA)
            c.run(EFFECTS['DFY_register_agi_breakthrough'])
            self.assertIn(IDEA, c.ideas)
            self.assertEqual(c.variables, before)
            self.assertIn(spirit, c.ideas)

    def test_ai_offline_and_pre_final_cannot_claim(self):
        for blocked in ('ai', 'offline', 'pre_final'):
            c = Country()
            c.flags['DFY_finalized'] = None
            if blocked == 'ai':
                c.ai = True
            elif blocked == 'offline':
                c.flags.pop('DFY_online')
            else:
                c.flags.pop('DFY_finalized')
            c.run(EFFECTS['DFY_register_agi_breakthrough'])
            self.assertNotIn(IDEA, c.ideas)
            self.assertFalse(c.global_flags)

    def test_bonus_values_assets_and_close_buttons(self):
        tree = parse((ROOT / 'dfy/common/ideas/dfy_open_source.txt').read_text(encoding='utf-8'))
        modifiers = field(field(field(field(tree, 'ideas'), 'country'), IDEA), 'modifier')
        self.assertEqual({e.key: float(e.value) for e in modifiers}, {
            'research_speed_factor': .10, 'industrial_capacity_factory': .10,
            'production_factory_max_efficiency_factor': .05, 'production_speed_buildings_factor': .05})
        for path, size in [('gfx/interface/dfy_agi/agi_breakthrough.dds', (960, 480)),
                           ('gfx/interface/ideas/dfy_open_source_victory.dds', (60, 68))]:
            reporter = Reporter()
            header = check_dds(ROOT / 'dfy' / path, path, reporter)
            self.assertEqual(reporter.count('错误'), 0, path)
            self.assertEqual((header['width'], header['height']), size)
        gui = parse((ROOT / 'dfy/common/scripted_guis/dfy_agi_milestone.txt').read_text(encoding='utf-8'))
        panel = field(field(gui, 'scripted_gui'), 'DFY_agi_super_event')
        actions = field(panel, 'effects')
        for name in ('DFY_agi_accept_click', 'DFY_agi_close_click'):
            self.assertEqual(field(field(actions, name), 'DFY_close_agi_super_event'), 'yes')
        decisions = parse((ROOT / 'dfy/common/decisions/dfy_agi_milestone.txt').read_text(encoding='utf-8'))
        preview = field(field(decisions, 'DFY_category'), 'DFY_debug_agi_super_preview')
        preview_effect = field(preview, 'complete_effect')
        self.assertFalse(any(e.key in ('add_ideas', 'set_global_flag', 'DFY_register_agi_breakthrough') for e, _ in walk(preview_effect)))


if __name__ == '__main__':
    unittest.main(verbosity=2)
