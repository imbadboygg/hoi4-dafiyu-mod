"""DeepSeek独立成长修正生命周期；状态模型不是引擎实测。"""
import unittest
from test_midgame import Country, EFFECTS, TRIGGERS, ROOT
from check_playability import parse, field, walk

TOKENS = {'DFY_ai_leader_initial', 'DFY_ai_leader_iterated', 'DFY_ai_leader_agi'}
TRAITS = field(parse((ROOT / 'dfy/common/country_leader/dfy_traits.txt').read_text(encoding='utf-8')), 'leader_traits')

def active(c):
    return c.dynamic_modifiers

class TraitGrowthTests(unittest.TestCase):
    def test_progression_replaces_previous_trait_once(self):
        c = Country()
        c.leader_traits.add('vanilla_trait')
        for flag, expected in [(None, 'initial'), ('DFY_iteration_done', 'iterated'), ('DFY_finalized', 'agi')]:
            if flag:
                c.flags[flag] = None
            for _ in range(3):
                c.run(EFFECTS['DFY_sync_trait_growth'])
            self.assertEqual(active(c), {'DFY_ai_trait_' + expected})
            self.assertFalse(c.matches(TRIGGERS['DFY_trait_growth_mismatch']))
            self.assertIn('vanilla_trait', c.leader_traits)
        self.assertEqual(c.pp, 500)

    def test_portrait_switch_does_not_change_traits_or_ideas(self):
        c = Country()
        c.flags.update({'DFY_display_mode_v1': None, 'DFY_finalized': None})
        c.run(EFFECTS['DFY_sync_trait_growth'])
        before = set(c.leader_traits), dict(c.ideas),set(c.dynamic_modifiers)
        for _ in range(4):
            c.run(EFFECTS['DFY_switch'])
            self.assertEqual(before, (c.leader_traits, c.ideas,c.dynamic_modifiers))

    def test_both_endings_preserve_vanilla_traits(self):
        for route in ('full', 'controlled'):
            with self.subTest(route=route):
                c = Country()
                c.ideas['DFY_spirit_2'] = None
                c.leader_traits.update({'vanilla_trait', 'DFY_ai_leader_iterated'})
                c.run(EFFECTS['DFY_finish_' + route])
                self.assertEqual(c.leader_traits, {'vanilla_trait'})
                self.assertEqual(c.dynamic_modifiers, {'DFY_ai_trait_agi'})
                self.assertIn('DFY_spirit_3_' + route, c.ideas)
                c.run(EFFECTS['DFY_finish_' + route])
                self.assertEqual(len(c.events), 1)

    def test_succession_and_conflicting_stage_cleanup(self):
        for spirit, expected in (('DFY_spirit_2', 'iterated'), ('DFY_spirit_3_full', 'agi'), ('DFY_spirit_3_controlled', 'agi')):
            c = Country()
            c.ideas[spirit] = None
            c.leader_traits = {'successor_vanilla_trait'}
            self.assertTrue(c.matches(TRIGGERS['DFY_trait_growth_mismatch']))
            c.run(EFFECTS['DFY_sync_trait_growth'])
            self.assertEqual(c.leader_traits, {'successor_vanilla_trait'})
            self.assertEqual(c.dynamic_modifiers, {'DFY_ai_trait_' + expected})
        c.leader_traits.update(TOKENS)
        c.run(EFFECTS['DFY_sync_trait_growth'])
        self.assertEqual(active(c), {'DFY_ai_trait_agi'})
        self.assertEqual(c.leader_traits, {'successor_vanilla_trait'})
        c.dynamic_modifiers.update({'DFY_ai_trait_initial','DFY_ai_trait_iterated'})
        self.assertTrue(c.matches(TRIGGERS['DFY_trait_growth_mismatch']))
        c.run(EFFECTS['DFY_sync_trait_growth'])
        self.assertEqual(active(c), {'DFY_ai_trait_agi'})

    def test_exact_growth_bonuses_and_event_connection(self):
        dynamic=parse((ROOT/'dfy/common/dynamic_modifiers/dfy_ai_trait.txt').read_text(encoding='utf-8'))
        for token, values in [('initial', (.20, .25, .20, .05)), ('iterated', (.35, .40, .30, .10)), ('agi', (.50, .60, .40, .20))]:
            modifiers = field(dynamic, 'DFY_ai_trait_' + token)
            actual = tuple(float(field(modifiers, key)) for key in ('research_speed_factor', 'planning_speed', 'production_factory_efficiency_gain_factor', 'max_planning_factor'))
            self.assertEqual(actual, values)
            self.assertIsNone(field(modifiers, 'stability_factor'))
            self.assertIsNone(field(modifiers, 'war_support_factor'))
            self.assertIsNone(field(modifiers, 'political_power_gain'))
            self.assertEqual(field(TRAITS, 'DFY_ai_leader_'+token)[0].key,'random')
            self.assertEqual(len(field(TRAITS, 'DFY_ai_leader_'+token)),1)
        events = parse((ROOT / 'dfy/events/dfy_events.txt').read_text(encoding='utf-8'))
        iteration = next(e.value for e in events if e.key == 'country_event' and field(e.value, 'id') == 'DFY.4')
        self.assertTrue(any(e.key == 'DFY_sync_trait_growth' for e, _ in walk(iteration)))

    def test_ai_and_offline_gates(self):
        for ai, online in ((True, True), (False, False)):
            c = Country()
            c.ai = ai
            if not online:
                c.flags.pop('DFY_online')
            c.run(EFFECTS['DFY_sync_trait_growth'])
            self.assertFalse(active(c))

    def test_daily_growth_uses_current_country_scope(self):
        path = ROOT / 'dfy/common/on_actions/dfy_leader_traits.txt'
        daily = field(field(parse(path.read_text(encoding='utf-8')), 'on_actions'), 'on_daily')
        entries = field(daily, 'effect')
        self.assertFalse(any(e.key == 'every_country' for e, _ in walk(entries)))
        self.assertEqual([e.key for e in entries], ['if'])
        branch = field(entries, 'if')
        self.assertEqual([(e.key, e.value) for e in field(branch, 'limit')], [
            ('is_ai', 'no'), ('has_country_flag', 'DFY_online'), ('DFY_trait_growth_mismatch', 'yes'),
        ])
        self.assertEqual(field(branch, 'DFY_sync_trait_growth'), 'yes')

    def test_offline_trait_name_takes_priority(self):
        path = ROOT / 'dfy/common/scripted_localisation/dfy_loc.txt'
        definition = next(e.value for e in parse(path.read_text(encoding='utf-8'))
                          if e.key == 'defined_text' and field(e.value, 'name') == 'DFYGetTraitName')
        branches = [e.value for e in definition if e.key == 'text']
        self.assertEqual(field(branches[0], 'localization_key'), 'DFY_trait_name_offline')
        c = Country()
        c.flags['DFY_finalized'] = None
        c.flags.pop('DFY_online')
        selected = next(field(branch, 'localization_key') for branch in branches
                        if c.matches(field(branch, 'trigger', [])))
        self.assertEqual(selected, 'DFY_trait_name_offline')
        c.flags['DFY_online'] = None
        selected = next(field(branch, 'localization_key') for branch in branches
                        if c.matches(field(branch, 'trigger', [])))
        self.assertEqual(selected, 'DFY_trait_name_agi')

if __name__ == '__main__':
    unittest.main(verbosity=2)
