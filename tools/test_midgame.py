"""对生成脚本运行小型状态模型回归；不冒充HOI4引擎实测。"""
from pathlib import Path
import unittest
from check_playability import parse, field

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / 'dfy'


def definitions(folder):
    return {entry.key: entry.value for path in (MOD / folder).glob('*.txt')
            for entry in parse(path.read_text(encoding='utf-8-sig'))}


EFFECTS = definitions('common/scripted_effects')
TRIGGERS = definitions('common/scripted_triggers')
DECISIONS = {e.key: e.value for path in (MOD/'common/decisions').glob('*.txt')
             for category in parse(path.read_text(encoding='utf-8')) if isinstance(category.value,list)
             for e in category.value}


class Country:
    def __init__(self):
        self.day, self.pp = 0, 500
        self.flags = {'DFY_online': None, 'DFY_compute_done': None}
        self.global_flags = set()
        self.ideas, self.variables, self.events = {}, {}, []
        self.leader_traits = set()
        self.dynamic_modifiers = set()
        self.avatar, self.ai = True, False
        self.debug = False
        self.generate_character_success = True
        self.capture_avatar_success = True
        self.generation_attempts = 0
        self.war, self.naval_base = False, False

    def number(self, value):
        value = self.variables.get(value, value)
        try:
            return float(value)
        except (ValueError, TypeError):
            return 0

    def advance(self, day):
        self.day = day
        self.flags = {k: v for k, v in self.flags.items() if v is None or v > day}
        self.ideas = {k: v for k, v in self.ideas.items() if v is None or v > day}

    def matches(self, entries):
        def one(e):
            key, v = e.key, e.value
            if key == 'tooltip':
                return True
            if key in ('AND', 'custom_trigger_tooltip'):
                return self.matches(v)
            if key == 'OR':
                return any(one(child) for child in v)
            if key == 'NOT':
                return not any(one(child) for child in v)
            if key == 'is_ai':
                return self.ai == (v == 'yes')
            if key == 'is_debug':
                return self.debug == (v == 'yes')
            if key == 'has_political_power':
                ops = {'=': lambda a, b: a == b, '>': lambda a, b: a > b, '<': lambda a, b: a < b,
                       '>=': lambda a, b: a >= b, '<=': lambda a, b: a <= b}
                return ops[e.op](self.pp, self.number(v))
            if key == 'any_character':
                # 仅模拟大肥鱼本体角色是否存在（区分角色已生成 vs 变量引用未绑定/失效）。
                assert len(v) == 1 and v[0].key == 'OR'
                expected = {('has_character_flag', 'DFY_avatar'),
                            ('has_trait', 'DFY_agi_leader'),
                            ('has_trait', 'DFY_agi_advisor')}
                assert {(child.key, child.value) for child in v[0].value} == expected
                return self.avatar
            if key == 'has_war':
                return self.war == (v == 'yes')
            if key == 'any_owned_state':
                assert len(v)==1 and v[0].key=='naval_base' and v[0].op=='>' and v[0].value=='0'
                return self.naval_base
            if key == 'check_variable':
                return all({'=': lambda a,b:a==b, '>':lambda a,b:a>b, '<':lambda a,b:a<b,
                            '>=':lambda a,b:a>=b, '<=':lambda a,b:a<=b}[x.op](self.number(x.key),self.number(x.value)) for x in v)
            if key == 'has_country_flag':
                return v in self.flags
            if key == 'has_global_flag':
                return v in self.global_flags
            if key == 'has_variable':
                return v in self.variables
            if key == 'var:DFY_character':
                # 区分变量存在与变量指向有效大肥鱼本体引用。
                assert all(e.key == 'has_character_flag' and e.value == 'DFY_avatar' for e in v)
                ref = self.variables.get('DFY_character')
                return ref in ('display-avatar', 'preverified-avatar') and self.avatar
            if key == 'has_idea':
                return v in self.ideas
            if key == 'has_country_leader_with_trait':
                return v in self.leader_traits
            if key == 'has_dynamic_modifier':
                return field(v,'modifier') in self.dynamic_modifiers
            if key == 'DFY_avatar_exists':
                return self.avatar == (v == 'yes')
            if key in TRIGGERS:
                return self.matches(TRIGGERS[key]) == (v == 'yes')
            raise AssertionError('状态模型不支持的条件：' + str(key))
        return all(one(e) for e in entries)

    def run(self, entries):
        matched = False
        for e in entries:
            key, v = e.key, e.value
            if key in ('if', 'else_if', 'else'):
                if key == 'if':
                    matched = False
                should_run = not matched and (key == 'else' or self.matches(field(v, 'limit', [])))
                if should_run:
                    matched = True
                    self.run([child for child in v if child.key != 'limit'])
                continue
            matched = False
            if key == 'set_country_flag':
                if isinstance(v, str):
                    self.flags[v] = None
                else:
                    self.flags[field(v, 'flag')] = self.day + int(field(v, 'days'))
            elif key == 'clr_country_flag':
                self.flags.pop(v, None)
            elif key == 'set_global_flag':
                self.global_flags.add(v)
            elif key == 'add_timed_idea':
                self.ideas[field(v, 'idea')] = self.day + int(field(v, 'days'))
            elif key == 'add_ideas':
                self.ideas[v] = None
            elif key == 'remove_ideas':
                self.ideas.pop(v, None)
            elif key == 'add_country_leader_trait':
                self.leader_traits.add(v)
            elif key == 'remove_country_leader_trait':
                self.leader_traits.discard(v)
            elif key == 'add_dynamic_modifier':
                self.dynamic_modifiers.add(field(v,'modifier'))
            elif key == 'remove_dynamic_modifier':
                self.dynamic_modifiers.discard(field(v,'modifier'))
            elif key == 'swap_ideas':
                self.ideas.pop(field(v, 'remove_idea'), None)
                self.ideas[field(v, 'add_idea')] = None
            elif key == 'set_variable':
                for child in v:
                    self.variables[child.key] = self.variables.get(child.value, child.value)
            elif key == 'add_to_variable':
                for child in v:
                    self.variables[child.key] = self.number(child.key)+self.number(child.value)
            elif key == 'clamp_variable':
                name = field(v,'var')
                self.variables[name] = min(self.number(name),self.number(field(v,'max')))
            elif key == 'add_political_power':
                self.pp += self.number(v)
            elif key == 'country_event':
                self.events.append(field(v, 'id'))
            elif key == 'hidden_effect':
                self.run(v)
            elif key == 'every_character':
                # Startup stores the existing ruler before generating the display character.
                assert field(field(v, 'limit'), 'is_country_leader') == 'yes'
                previous_scope = field(field(v, 'PREV'), 'set_variable')
                assert field(previous_scope, 'DFY_original_leader') == 'PREV'
                self.variables['DFY_original_leader'] = 'original-leader'
            elif key == 'generate_character':
                assert field(v, 'token_base') == 'DFY_dafiyu_display'
                self.generation_attempts += 1
                if self.generate_character_success:
                    self.avatar = True
            elif key == 'DFY_capture_avatar':
                if self.avatar and self.capture_avatar_success:
                    self.variables['DFY_character'] = 'display-avatar'
            elif key in ('log', 'custom_effect_tooltip'):
                continue
            elif key == 'remove_decision_on_cooldown':
                # This lifecycle model has no engine decision-cooldown state.
                continue
            elif key in EFFECTS:
                self.run(EFFECTS[key])
            else:
                raise AssertionError('状态模型不支持的效果：' + str(key))

    def take(self, key):
        dec = DECISIONS[key]
        cost = self.number(field(dec, 'cost', '0'))
        if self.pp < cost or not self.matches(field(dec, 'visible', [])) or not self.matches(field(dec, 'available', [])):
            return False
        self.pp -= cost
        self.run(field(dec, 'complete_effect'))
        return True


class MidgameTests(unittest.TestCase):
    def test_old_assignments_are_replaced_by_propaganda(self):
        self.assertFalse(any(key.startswith('DFY_commission_') for key in DECISIONS))
        self.assertEqual(len([key for key in DECISIONS if key.startswith('DFY_campaign_')]),8)

    def test_growth_replay_once_and_no_extra_rewards(self):
        c = Country()
        c.flags.update({'DFY_data_done': None, 'DFY_iteration_done': None})
        for _ in range(6):
            c.run(EFFECTS['DFY_read_missing_memory'])
        self.assertEqual(c.events, ['DFY.201', 'DFY.202', 'DFY.203'])
        self.assertEqual(c.pp, 500)
        self.assertFalse(c.ideas)

    def test_both_endings_exclusive_and_idempotent(self):
        for route, event in [('full', 'DFY.211'), ('controlled', 'DFY.212')]:
            with self.subTest(route=route):
                c = Country()
                c.ideas['DFY_spirit_2'] = None
                c.run(EFFECTS['DFY_finish_' + route])
                c.run(EFFECTS['DFY_finish_' + route])
                other = 'controlled' if route == 'full' else 'full'
                c.run(EFFECTS['DFY_finish_' + other])
                self.assertEqual(c.events, [event])
                self.assertEqual(set(c.ideas), {'DFY_spirit_3_' + route, 'DFY_open_source_victory'})
                self.assertEqual(c.dynamic_modifiers, {'DFY_ai_trait_agi'})
                self.assertFalse(c.leader_traits)
                self.assertIn('DFY_' + route + '_contract', c.flags)
                self.assertNotIn('DFY_' + other + '_contract', c.flags)
                self.assertEqual(c.pp, 500)


if __name__ == '__main__':
    unittest.main(verbosity=2)
