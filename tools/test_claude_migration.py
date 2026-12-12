"""执行生成的转任脚本子集，验证退款、防重复和添加失败保护；不是引擎实测。"""
from dataclasses import dataclass, field as datafield
from pathlib import Path
import unittest
from check_playability import parse, field

ROOT = Path(__file__).resolve().parents[1]
EFFECTS = {e.key: e.value for e in parse((ROOT / 'dfy/common/scripted_effects/dfy_ai_effects.txt').read_text(encoding='utf-8'))}


@dataclass
class Character:
    roles: set
    active: str | None = None
    claude: bool = True


@dataclass
class Country:
    characters: list
    pp: int = 200
    ai: bool = False
    flags: set = datafield(default_factory=lambda: {'DFY_online', 'DFY_iteration_done'})
    allow_add: bool = True

    def matches(self, entries, character=None):
        def one(e):
            k, v = e.key, e.value
            if k == 'OR':
                return any(one(child) for child in v)
            if k == 'NOT':
                return not any(one(child) for child in v)
            if k == 'is_ai':
                return self.ai == (v == 'yes')
            if k == 'has_country_flag':
                return v in self.flags
            if k == 'has_trait':
                assert v == 'DFY_ai_claude_trait' and character is not None
                return character.claude
            if k == 'has_advisor_role':
                return v in character.roles
            if k == 'has_idea_with_trait':
                assert v == 'DFY_ai_claude_trait'
                return any(c.claude and c.active is not None for c in self.characters)
            raise AssertionError('模型不支持条件：' + k)
        return all(one(e) for e in entries)

    def run(self, entries, character=None):
        for e in entries:
            k, v = e.key, e.value
            if k == 'limit':
                continue
            if k == 'if':
                if self.matches(field(v, 'limit', []), character):
                    self.run(v, character)
            elif k == 'every_character':
                for c in self.characters:
                    if self.matches(field(v, 'limit', []), c):
                        self.run(v, c)
            elif k == 'PREV':
                self.run(v)
            elif k == 'add_advisor_role':
                advisor = field(v, 'advisor')
                assert field(advisor, 'idea_token') == 'DFY_ai_claude_theorist_advisor'
                assert field(advisor, 'cost') == '150'
                if self.allow_add:
                    character.roles.add(field(advisor, 'slot'))
            elif k == 'remove_advisor_role':
                slot = field(v, 'slot')
                character.roles.remove(slot)
                if character.active == slot:
                    character.active = None
            elif k == 'add_political_power':
                self.pp += int(v)
            elif k == 'set_country_flag':
                self.flags.add(v)
            elif k in EFFECTS:
                self.run(EFFECTS[k], character)
            else:
                raise AssertionError('模型不支持效果：' + k)

    def migrate(self, legacy=False):
        self.run(EFFECTS['DFY_reassign_claude_command' if legacy else 'DFY_reassign_claude_theorist'])


class MigrationTest(unittest.TestCase):
    def test_legacy_slots_incumbent_and_candidate(self):
        for slot in ('navy_chief', 'high_command'):
            for active in (None, slot):
                with self.subTest(slot=slot, active=active):
                    c = Character({slot}, active)
                    other = Character({'theorist'}, 'theorist', False)
                    country = Country([c, other])
                    # A past naval->command refund must not block refunding a
                    # subsequently paid high-command appointment.
                    country.flags.add('DFY_claude_reassignment_refunded')
                    country.migrate(legacy=True)
                    self.assertEqual(c.roles, {'theorist'})
                    self.assertIsNone(c.active)
                    self.assertEqual(country.pp, 350 if active else 200)
                    self.assertEqual(other.roles, {'theorist'})
                    self.assertEqual(other.active, 'theorist')
                    country.migrate()
                    self.assertEqual(country.pp, 350 if active else 200)
                    # Appointing the new role must not enable another refund.
                    c.active = 'theorist'
                    country.migrate()
                    self.assertEqual(country.pp, 350 if active else 200)

    def test_failed_role_addition_preserves_old_job_and_money(self):
        for slot in ('navy_chief', 'high_command'):
            c = Character({slot}, slot)
            country = Country([c], allow_add=False)
            country.migrate()
            self.assertEqual(c.roles, {slot})
            self.assertEqual(c.active, slot)
            self.assertEqual(country.pp, 200)

    def test_stage_and_ai_gates(self):
        for ai, flags in ((True, {'DFY_online', 'DFY_iteration_done'}),
                          (False, {'DFY_online'}), (False, {'DFY_iteration_done'})):
            c = Character({'high_command'}, 'high_command')
            country = Country([c], ai=ai, flags=flags)
            country.migrate()
            self.assertEqual(c.roles, {'high_command'})
            self.assertEqual(country.pp, 200)

    def test_generated_theorist_bonuses(self):
        traits = parse((ROOT / 'dfy/common/country_leader/dfy_ai_traits.txt').read_text(encoding='utf-8'))
        trait = field(field(traits, 'leader_traits'), 'DFY_ai_claude_trait')
        modifiers = {e.key: float(e.value) for e in trait if e.key not in ('random', 'sprite', 'command_power')}
        expected = {k: .25 for k in ('land_mastery_gain_factor', 'naval_mastery_gain_factor', 'air_mastery_gain_factor')}
        expected.update({k: .15 for k in ('experience_gain_army', 'experience_gain_navy', 'experience_gain_air',
                                         'experience_gain_army_factor', 'experience_gain_navy_factor', 'experience_gain_air_factor')})
        self.assertEqual(modifiers, expected)
        self.assertEqual(field(trait, 'sprite'), '14')


if __name__ == '__main__':
    unittest.main(verbosity=2)
