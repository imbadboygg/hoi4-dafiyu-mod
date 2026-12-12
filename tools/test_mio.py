"""枚举 MIO 成长路线与主线阶段，有原版资料时额外检查引用。"""
import argparse
from collections import deque
from datetime import datetime
from pathlib import Path
import json
import re
import sys

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, 'reconfigure'):
        _stream.reconfigure(encoding='utf-8', errors='replace')

from check_playability import MOD, field, native_sprites, parse, walk
from validate_mod import find_game_root


def read(path):
    return parse(path.read_text(encoding='utf-8-sig'))


def values(entries):
    return {e.value for e in entries if e.key is None}


def evaluate(entries, state, scripted):
    """只实现本扩展使用的条件子集；未知条件报错，避免误判为通过。"""
    def one(e):
        if e.key in ('owner', 'AND'):
            return evaluate(e.value, state, scripted)
        if e.key == 'OR':
            return any(one(child) for child in e.value)
        if e.key == 'NOT':
            return not evaluate(e.value, state, scripted)
        if e.key == 'has_country_flag':
            return e.value in state['flags']
        if e.key == 'has_idea':
            return e.value in state.get('ideas', set())
        if e.key == 'has_dlc':
            return e.value in state['dlcs']
        if e.key == 'is_ai':
            return state['ai'] == (e.value == 'yes')
        if e.key == 'always':
            return e.value == 'yes'
        if e.key == 'has_mio_size':
            return {'>': state['size'] > float(e.value), '<': state['size'] < float(e.value),
                    '=': state['size'] == float(e.value)}[e.op]
        if e.key in scripted:
            return evaluate(scripted[e.key], state, scripted) == (e.value == 'yes')
        raise ValueError('未支持的检查条件：' + str(e.key))
    return all(one(e) for e in entries)


def reachable(traits, state, scripted):
    """以组织等级为可用点数上界，遍历所有合法点法，覆盖顺序和互斥。"""
    queue, seen = deque([frozenset()]), {frozenset()}
    while queue:
        chosen = queue.popleft()
        if len(chosen) >= state['size']:
            continue
        for token, trait in traits.items():
            if token in chosen or values(field(trait, 'mutually_exclusive', [])) & chosen:
                continue
            any_parents = values(field(trait, 'any_parent', []))
            all_parents = values(field(trait, 'all_parents', []))
            if any_parents and not any_parents & chosen:
                continue
            if not all_parents <= chosen:
                continue
            if not evaluate(field(trait, 'available', []), state, scripted):
                continue
            nxt = chosen | {token}
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def official_references(game):
    base = game / 'common/military_industrial_organization/organizations'
    generic = read(base / '00_generic_organization.txt')
    official_doc = (base / '_documentation.md').read_text(encoding='utf-8-sig')
    official_equipment = {v for e, _ in walk(generic) if e.key in ('equipment_type', 'limit_to_equipment_type')
                          for v in values(e.value)}
    official_equipment |= {e.key for e in read(game / 'common/equipment_groups/mio_equipment_groups.txt')}
    tech_tags = set()
    for p in (game / 'common/technology_tags').glob('*.txt'):
        tech_tags |= values(field(read(p), 'technology_categories', []))
    official_production = {e.key for b, _ in walk(generic) if b.key == 'production_bonus' for e in b.value}
    official_stats = set(re.findall(r'^- `([^`]+)`', official_doc, re.M))
    org_modifiers = set(re.findall(r'\bmilitary_industrial_organization_\w+\b', official_doc))
    return {
        'equipment_type': official_equipment, 'research_categories': tech_tags,
        'equipment_bonus': official_stats, 'production_bonus': official_production,
        'organization_modifier': org_modifiers,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description='大肥鱼 MIO 引用与成长路线检查')
    parser.add_argument('--game', help='HOI4 安装目录（默认自动探测）')
    parser.add_argument('--no-report', action='store_true', help='仅输出终端结果，不写入 JSON 报告')
    parser.add_argument('--report', default=None, help='可选：指定 JSON 报告输出路径')
    args = parser.parse_args([] if argv is None else argv)
    errors, cases, notes = [], [], []
    def check(ok, message):
        if not ok:
            errors.append(message)

    game = find_game_root(args.game)
    official = None
    if game is not None:
        try:
            official = official_references(game)
        except FileNotFoundError:
            notes.append('原版 MIO 资料不完整，跳过官方字段比对。')
    else:
        notes.append('未找到 HOI4，跳过官方字段比对，原版图标仅核对已知名称。')
    sprites = native_sprites(game, notes)
    for p in (MOD / 'interface').glob('*.gfx'):
        sprites.update(re.findall(r'\bname\s*=\s*"([^"]+)"', p.read_text(encoding='utf-8-sig')))
    loc = set(re.findall(r'^\s+([\w.]+):\d', (MOD / 'localisation/simp_chinese/dfy_l_simp_chinese.yml')
                        .read_text(encoding='utf-8-sig'), re.M))
    scripted = {e.key: e.value for p in (MOD / 'common/scripted_triggers').glob('*.txt') for e in read(p)}
    orgs = read(MOD / 'common/military_industrial_organization/organizations/DFY_ai_organizations.txt')
    decisions = field(read(MOD / 'common/decisions/dfy_mio_decisions.txt'), 'DFY_category', [])
    establish = field(decisions, 'DFY_mio_establish', [])
    gates = field(establish, 'visible', []) + field(establish, 'available', [])
    check(field(establish, 'cost') == '100', '成立费用应为100政治点')
    effects = field(establish, 'complete_effect', [])
    check(field(effects, 'set_country_flag') == 'DFY_mio_established', '成立未设置联合体标记')
    check({e.key for e in effects} == {'set_country_flag', 'country_event'}, '成立不应自动任命或赋予全国buff')
    manual = field(decisions, 'DFY_mio_manual', [])
    check(field(manual, 'cost') == '0', '使用手册必须免费')
    check({e.key for e in field(manual, 'complete_effect', [])} == {'country_event'}, '手册不应发放奖励')
    events = {field(e.value, 'id') for e in read(MOD / 'events/dfy_mio_events.txt') if e.key == 'country_event'}
    for e, _ in walk(decisions):
        if e.key == 'country_event':
            check(field(e.value, 'id') in events, '决议引用未定义事件')

    basic = dict(flags={'DFY_online', 'DFY_compute_done'}, dlcs={'Arms Against Tyranny'}, ai=False, size=10)
    check(evaluate(gates, basic, scripted), '扩容验收后成立入口应开放')
    for label, changes in [('AI', dict(ai=True)), ('无DLC', dict(dlcs=set())),
                           ('未扩容', dict(flags={'DFY_online'})),
                           ('已成立', dict(flags=basic['flags'] | {'DFY_mio_established'}))]:
        check(not evaluate(gates, basic | changes, scripted), label + '不应能成立联合体')
    check(evaluate(field(manual, 'visible', []), basic | dict(dlcs=set()), scripted), '无DLC玩家应能查看手册')

    expected_stage = {'qwen': 'DFY_compute_done', 'glm': 'DFY_compute_done', 'kimi': 'DFY_data_done',
                      'gpt': 'DFY_iteration_done', 'claude': 'DFY_iteration_done', 'doubao': 'DFY_online'}
    check({e.key for e in orgs} == {'DFY_mio_' + k for k in expected_stage}, '六家组织定义不完整或重复')
    all_tokens = set()
    total_states = 0
    for org in orgs:
        body, token = org.value, org.key
        key = token.removeprefix('DFY_mio_')
        check(set(e.key for e in field(body, 'allowed', [])) == {'has_dlc'}, token + '初始化不能依赖动态国旗或国家AI状态')
        eq = values(field(body, 'equipment_type', []))
        tech = values(field(body, 'research_categories', []))
        check(bool(eq), token + '缺少装备范围')
        check(bool(tech), token + '缺少科技分类')
        if official is not None:
            check(eq <= official['equipment_type'], token + '存在未知装备范围：' + str(eq - official['equipment_type']))
            check(tech <= official['research_categories'], token + '存在未知科技分类：' + str(tech - official['research_categories']))
        initial = field(body, 'initial_trait', [])
        traits = {field(e.value, 'token'): e.value for e in body if e.key == 'trait'}
        check(len(traits) == 11, token + '应有11个可选节点')
        check(not all_tokens & traits.keys(), token + '特质token跨组织冲突')
        all_tokens |= traits.keys()
        coords = [(field(field(t, 'position', []), 'x'), field(field(t, 'position', []), 'y')) for t in traits.values()]
        check(len(coords) == len(set(coords)), token + '成长树节点坐标重叠')
        for name, t in [(token + '_initial', initial)] + list(traits.items()):
            parents = values(field(t, 'any_parent', [])) | values(field(t, 'all_parents', []))
            check(parents <= traits.keys() and name not in parents, name + '父节点引用错误')
            for parent in parents & traits.keys():
                check(float(field(field(traits[parent], 'position', []), 'y')) < float(field(field(t, 'position', []), 'y')),
                      name + '父节点必须在上方（同时排除循环）')
            exclusions = values(field(t, 'mutually_exclusive', []))
            check(exclusions <= traits.keys() and name not in exclusions, name + '互斥引用错误')
            for other in exclusions & traits.keys():
                check(name in values(field(traits[other], 'mutually_exclusive', [])), name + '互斥必须双向声明')
            limits = values(field(t, 'limit_to_equipment_type', []))
            check(limits <= eq, name + '装备限制不属于本组织')
            for block in ('equipment_bonus', 'production_bonus', 'organization_modifier'):
                if official is not None:
                    check({e.key for e in field(t, block, [])} <= official[block], name + '包含未知' + block)
                for stat in field(t, block, []):
                    check(-1 < float(stat.value) < 3, name + '数值可能造成负属性或花费')
            if key == 'qwen' and 'support_equipment' in (limits or eq):
                check({e.key for e in field(t, 'equipment_bonus', [])} <= {'reliability', 'build_cost_ic'},
                      name + '支援装备不支持进攻防御属性，需限制为步兵装备')
        for e, _ in walk(body):
            if e.key in ('name', 'text'):
                check(e.value in loc, token + '缺少本地化：' + str(e.value))
            if e.key == 'icon':
                check(e.value in sprites, token + '缺少图标：' + str(e.value))

        available = field(body, 'available', [])
        visible = field(body, 'visible', [])
        check(not evaluate(field(body, 'allowed', []), basic | dict(dlcs=set()), scripted), token + '无DLC不应创建组织')
        check(evaluate(field(body, 'allowed', []), basic | dict(flags=set(), ai=True), scripted), token + '开局动态状态不应阻止创建实例')
        check(not evaluate(available, basic, scripted), token + '未成立不应可用')
        check(not evaluate(visible, basic | dict(ai=True), scripted), token + 'AI不应显示')
        check(not evaluate(available, basic | dict(flags=basic['flags'] | {'DFY_mio_established'}, ai=True), scripted), token + 'AI不应可用')
        stage_flag = expected_stage[key]
        for stage_name, stage_flags in [('未上线', set()), ('扩容', basic['flags']),
                         ('枢纽', basic['flags'] | {'DFY_data_done'}),
                         ('迭代', basic['flags'] | {'DFY_data_done', 'DFY_iteration_done'})]:
            state = basic | dict(flags=stage_flags | {'DFY_mio_established'})
            check(evaluate(available, state, scripted) == (stage_flag in stage_flags), token + stage_name + '开放条件错误')
        full = basic | dict(flags=basic['flags'] | {'DFY_mio_established', 'DFY_data_done', 'DFY_iteration_done'})
        for stage, changes in [('迭代未AGI', {}), ('完全体', dict(ideas={'DFY_spirit_3_full'})),
                               ('受控', dict(ideas={'DFY_spirit_3_controlled'})), ('终章标记', dict(flags=full['flags'] | {'DFY_finalized'}))]:
            for size in (4, 5, 7, 8, 10):
                state = full | changes | dict(size=size)
                states = reachable(traits, state, scripted)
                total_states += len(states)
                union = set().union(*states)
                terminals = {token + '_agi_prototype', token + '_agi_series'}
                expected = stage != '迭代未AGI' and size >= 8
                check((terminals <= union) == expected, f'{token}/{stage}/{size}级：AGI路线开放或可达性错误')
                check(not any(terminals <= s for s in states), token + '两条AGI路线不可兼得')
                if size < 5:
                    check(token + '_integration' not in union, token + '验证节点等级门槛失效')
                if expected and size == 10:
                    check(traits.keys() <= union, token + '存在不可达节点')
                    check(max(map(len, states)) == 9, token + '完整路线应恰好9节点')
                    for specialty in ('special_a', 'special_b'):
                        for terminal in terminals:
                            check(any({token + '_' + specialty, terminal} <= s for s in states), token + '专精导致终盘软锁')
                cases.append(dict(organization=token, stage=stage, size=size, reachable_sets=len(states)))

    report = dict(created_at=datetime.now().astimezone().isoformat(timespec='seconds'),
                  engine_tested=False, status='通过' if not errors else '失败', errors=errors,
                  organizations=len(orgs), selectable_traits=len(all_tokens), scenario_count=len(cases),
                  reachable_state_count=total_states, scenarios=cases,
                  basis=['模组脚本条件评估及成长路线枚举'], notes=notes,
                  limits=['本脚本不启动游戏，无法确认引擎加载、界面布局或实际装备数值', '只检查新局初始化方案，不验证旧存档注入'])
    if official is not None:
        report['basis'].append('原版 MIO 说明文档、通用组织定义和科技分类')
    if args.report and not args.no_report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    for note in notes:
        print('[提示] ' + note)
    print(f'{report["status"]}：{len(orgs)}家组织，{len(all_tokens)}个节点，{len(cases)}个阶段/等级场景，{total_states}条状态记录。')
    for error in errors:
        print('错误：' + error)
    return bool(errors)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
