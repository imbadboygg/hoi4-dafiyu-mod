"""执行生成的宣传脚本，验证配额、真实费用、到期边界和纯美术操作。"""
import unittest
from test_midgame import Country, EFFECTS, TRIGGERS, DECISIONS, MOD
from check_playability import parse, field

def new_country():
    c=Country()
    c.run(EFFECTS['DFY_init_propaganda'])
    return c

class PropagandaTests(unittest.TestCase):
    def test_timed_flags_use_explicit_positive_value(self):
        # Engine save inspection found omitted values persisted as zero.
        def check(entries):
            for entry in entries:
                if entry.key == 'set_country_flag' and isinstance(entry.value,list):
                    self.assertEqual(field(entry.value,'value'),'1')
                if isinstance(entry.value,list):
                    check(entry.value)
        for key,body in EFFECTS.items():
            if key.startswith('DFY_begin_prop_') or key=='DFY_assign_propaganda_slot':
                check(body)

    def test_initial_one_slot_and_no_double_payment(self):
        c=new_country()
        self.assertTrue(c.take('DFY_campaign_research'))
        self.assertEqual(c.pp,450)
        self.assertEqual(c.ideas,{'DFY_prop_research':90})
        self.assertEqual(c.flags['DFY_prop_slot_1_busy'],90)
        self.assertFalse(c.take('DFY_campaign_unity'))
        self.assertFalse(c.take('DFY_campaign_research'))
        c.run(EFFECTS['DFY_begin_prop_research'])
        self.assertEqual(c.number('DFY_prop_cost_research'),75)
        self.assertEqual(c.pp,450)

    def test_90_day_effect_30_day_same_campaign_interval(self):
        c=new_country()
        self.assertTrue(c.take('DFY_campaign_research'))
        c.advance(89)
        self.assertIn('DFY_prop_research',c.ideas)
        self.assertFalse(c.take('DFY_campaign_unity'))
        c.advance(90)
        self.assertNotIn('DFY_prop_research',c.ideas)
        self.assertNotIn('DFY_prop_slot_1_busy',c.flags)
        self.assertFalse(c.take('DFY_campaign_research'))
        self.assertTrue(c.take('DFY_campaign_unity'))
        c.advance(120)
        # Research is off cooldown, but unity still occupies the only slot.
        self.assertFalse(c.take('DFY_campaign_research'))
        c.advance(180)
        self.assertTrue(c.take('DFY_campaign_research'))
        self.assertEqual(c.pp,325)

    def test_stage_expands_to_two_then_three_without_reset(self):
        c=new_country()
        self.assertTrue(c.take('DFY_campaign_industry'))
        c.flags['DFY_iteration_done']=None
        self.assertTrue(c.take('DFY_campaign_research'))
        self.assertFalse(c.take('DFY_campaign_unity'))
        c.flags['DFY_finalized']=None
        self.assertTrue(c.take('DFY_campaign_unity'))
        self.assertEqual(len(c.ideas),3)
        self.assertFalse(c.take('DFY_campaign_construction'))
        self.assertEqual({c.number('DFY_prop_slot_'+str(n)) for n in (1,2,3)},{1,2,5})
        before=dict(c.variables)
        c.run(EFFECTS['DFY_init_propaganda'])
        self.assertEqual(c.variables,before)

    def test_price_increases_and_caps_at_base_plus_50(self):
        c=new_country(); c.pp=10000
        paid=[]
        for day in (0,120,240,360,480):
            c.advance(day)
            before=c.pp
            self.assertTrue(c.take('DFY_campaign_industry'))
            paid.append(before-c.pp)
        self.assertEqual(paid,[75,100,125,125,125])

    def test_war_port_stage_ai_and_offline_gates_do_not_charge(self):
        c=new_country()
        self.assertFalse(c.take('DFY_campaign_army'))
        c.flags['DFY_iteration_done']=None
        self.assertFalse(c.take('DFY_campaign_army'))
        c.war=True
        self.assertTrue(c.take('DFY_campaign_army'))
        for key in ('air','navy','logistics'):
            x=new_country()
            self.assertFalse(x.take('DFY_campaign_'+key))
            self.assertEqual(x.pp,500)
        c=new_country();c.flags['DFY_data_done']=None
        self.assertFalse(c.take('DFY_campaign_navy'))
        c.naval_base=True
        self.assertTrue(c.take('DFY_campaign_navy'))
        for blocked in ('ai','offline'):
            x=new_country()
            if blocked=='ai':x.ai=True
            else:x.flags.pop('DFY_online')
            self.assertFalse(x.take('DFY_campaign_research'))
            self.assertEqual(x.pp,500)

    def test_gallery_cycles_and_style_never_award_bonuses(self):
        c=new_country()
        before=(dict(c.ideas),dict(c.flags),c.pp,set(c.leader_traits))
        self.assertTrue(c.take('DFY_prop_browse'))
        for _ in range(16):c.run(EFFECTS['DFY_prop_next_poster'])
        self.assertEqual(c.number('DFY_prop_preview'),1)
        c.run(EFFECTS['DFY_prop_toggle_industry_art'])
        c.run(EFFECTS['DFY_prop_toggle_industry_art'])
        c.run(EFFECTS['DFY_prop_close_gallery'])
        self.assertEqual((c.ideas,c.flags,c.pp,c.leader_traits),before)

    def test_no_overlap_between_growth_and_development(self):
        traits=parse((MOD/'common/dynamic_modifiers/dfy_ai_trait.txt').read_text(encoding='utf-8'))
        ideas=field(field(parse((MOD/'common/ideas/dfy_ideas.txt').read_text(encoding='utf-8')),'ideas'),'country')
        native={e.key for e in field(traits,'DFY_ai_trait_agi') if e.key!='enable'}
        for name in ('DFY_spirit_1','DFY_spirit_2','DFY_spirit_3_full','DFY_spirit_3_controlled'):
            development={e.key for e in field(field(ideas,name),'modifier')}
            self.assertFalse(native & development)

    def test_every_campaign_has_real_cost_and_same_lifecycle(self):
        c=new_country();c.pp=10000;c.war=True;c.naval_base=True
        c.flags.update({'DFY_data_done':None,'DFY_iteration_done':None,'DFY_finalized':None})
        expected={'research':50,'industry':75,'construction':75,'logistics':75,'unity':50,'army':100,'air':100,'navy':75}
        for key,cost in expected.items():
            x=new_country();x.pp=10000;x.war=True;x.naval_base=True;x.flags.update(c.flags)
            self.assertTrue(x.take('DFY_campaign_'+key),key)
            self.assertEqual(x.pp,10000-cost,key)
            self.assertEqual(x.ideas['DFY_prop_'+key],90,key)
            self.assertEqual(x.flags['DFY_prop_lock_'+key],120,key)

if __name__=='__main__':unittest.main(verbosity=2)
