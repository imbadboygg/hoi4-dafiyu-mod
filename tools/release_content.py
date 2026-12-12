"""正式版版本号、平衡数值与宣传活动配置。"""
VERSION = '1.2.0'
SUPPORTED_VERSION = '1.20.*'

SPIRITS = {
 'DFY_spirit_1': dict(industrial_capacity_factory=.10, production_speed_buildings_factor=.10, production_factory_max_efficiency_factor=.05, consumer_goods_factor=-.05, political_power_gain=.30, stability_factor=.10, war_support_factor=.10),
 'DFY_spirit_2': dict(industrial_capacity_factory=.30, production_speed_buildings_factor=.25, production_factory_max_efficiency_factor=.10, consumer_goods_factor=-.10, political_power_gain=.50, stability_factor=.15, war_support_factor=.15, army_org_factor=.05),
 'DFY_spirit_3_full': dict(industrial_capacity_factory=.50, production_speed_buildings_factor=.35, production_factory_max_efficiency_factor=.20, consumer_goods_factor=-.15, political_power_gain=.80, stability_factor=.20, war_support_factor=.25, army_org_factor=.10, army_attack_factor=.15, army_defence_factor=.15, conscription_factor=.25),
 'DFY_spirit_3_controlled': dict(industrial_capacity_factory=.50, production_speed_buildings_factor=.35, production_factory_max_efficiency_factor=.20, consumer_goods_factor=-.15, political_power_gain=.80, stability_factor=.30, war_support_factor=.35, army_org_factor=.10, army_attack_factor=.10, army_defence_factor=.10, conscription_factor=.25),
}

CAMPAIGNS = [
 dict(key='research', title='人人学技术，个个当尖兵！', cost=50, stage='', extra='', icon='generic_research', art='01_research_B_v2.png', buffs=dict(research_speed_factor=.15, land_mastery_gain_factor=.15, naval_mastery_gain_factor=.15, air_mastery_gain_factor=.15), summary='科研速度+15%；陆海空学说精通增长各+15%。'),
 dict(key='industry', title='机器不停，军备不断！', cost=75, stage='DFY_compute_done', extra='', icon='generic_industry', art='industry_A_constructivist.png', buffs=dict(industrial_capacity_factory=.20, production_factory_efficiency_gain_factor=.25), summary='工厂产出+20%；生产效率增长+25%。'),
 dict(key='construction', title='多建一座厂，多一分胜算！', cost=75, stage='DFY_compute_done', extra='', icon='generic_industry', art='03_construction_A_v2.png', buffs=dict(production_speed_buildings_factor=.25, industry_repair_factor=.50), summary='建造速度+25%；工厂修复速度+50%。'),
 dict(key='logistics', title='前方要什么，后方送什么！', cost=75, stage='DFY_data_done', extra='', icon='generic_military', art='04_logistics_B_v2.png', buffs=dict(supply_consumption_factor=-.15, supply_factor=.15), summary='补给消耗−15%；补给能力+15%。'),
 dict(key='unity', title='千家万户一条心，前线后方一家人！', cost=50, stage='', extra='', icon='generic_fundraising', art='05_unity_B_v2.png', buffs=dict(stability_factor=.10, war_support_factor=.15, conscription_factor=.15), summary='稳定度+10个百分点；战争支持度+15个百分点；募兵人口倍率+15%。'),
 dict(key='army', title='先算清楚，再打出去！', cost=100, stage='DFY_iteration_done', extra='has_war = yes', icon='generic_military', art='06_strategy_A_v2.png', buffs=dict(army_attack_factor=.15, army_morale_factor=.20), summary='陆军攻击+15%；陆军组织度恢复速度+20%。'),
 dict(key='air', title='让每一架飞机都平安返航！', cost=100, stage='DFY_iteration_done', extra='has_war = yes', icon='generic_military', art='07_airforce_A_v2.png', buffs=dict(air_mission_efficiency=.10, air_accidents_factor=-.25), summary='空军任务效率+10%；空军事故几率−25%。'),
 dict(key='navy', title='从船台到远洋，寸海必争！', cost=75, stage='DFY_data_done', extra='any_owned_state = { naval_base > 0 }', icon='generic_military', art='08_navy_B_v2.png', buffs=dict(industrial_capacity_dockyard=.20, repair_speed_factor=.25), summary='海军船坞产出+20%；舰船修理速度+25%。'),
]
