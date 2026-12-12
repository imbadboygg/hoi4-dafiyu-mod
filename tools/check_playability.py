"""检查模组结构、资源、跨文件引用与玩法约束，不启动游戏。"""
import argparse
from dataclasses import dataclass
from pathlib import Path
import json
import re
import sys

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, 'reconfigure'):
        _stream.reconfigure(encoding='utf-8', errors='replace')

from validate_mod import Reporter, Validator, find_game_root

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / 'dfy'

# 仅放行 1.2.0 实际引用的原版名称。缺少注册表时仍能发现拼写错误和缺失的模组图标。
NATIVE_SPRITES = {
    'countrytechtreeview.gfx': {'GFX_tiled_window'},
    'eventwindow.gfx': {'GFX_event_option_entry'},
    'general_stuff.gfx': {'GFX_closebutton'},
    'military_industrial_organization/industrial_organization_department_icons.gfx': {
        'GFX_generic_mio_department_icon_facilities',
    },
    'military_industrial_organization/industrial_organization_policies_and_traits_icons.gfx': {
        'GFX_generic_mio_trait_icon_' + name for name in (
            'air_ground_attack', 'anti_air_attack', 'ap_attack', 'armor_value', 'defense',
            'efficiency_cap', 'fuel_consumption', 'max_strength', 'maximum_speed',
            'naval_range', 'production_capacity', 'reliability', 'soft_attack', 'sub_visibility',
        )
    },
}


def native_sprites(game, notes):
    registered = set()
    for name, offline_names in NATIVE_SPRITES.items():
        if game is None or not (game / 'interface' / name).is_file():
            if game is not None:
                notes.append(f'[提示] 缺少原版 {name}，仅核对 1.2.0 已知引用。')
            registered.update(offline_names)
        else:
            source = (game / 'interface' / name).read_text(encoding='utf-8-sig')
            registered.update(re.findall(r'\bname\s*=\s*"(GFX_[^"]+)"', source))
    return registered


@dataclass
class Entry:
    key: str | None
    op: str | None
    value: object
    line: int


TOKEN = re.compile(r'\s+|\#[^\n]*|"(?:\\.|[^"\\])*"|[{}]|<=|>=|!=|=|<|>|[^\s{}=<>!"#]+')


def parse(text):
    tokens, offset = [], 0
    for m in TOKEN.finditer(text):
        if m.start() != offset:
            raise ValueError(f'第{text[:offset].count(chr(10))+1}行存在未闭合字符串或非法字符')
        v = m.group()
        if not v.isspace() and not v.startswith('#'):
            tokens.append((v, text[:m.start()].count('\n') + 1))
        offset = m.end()
    if offset != len(text):
        raise ValueError('文件末尾存在未闭合字符串')
    cursor = 0

    def block(nested=False):
        nonlocal cursor
        result = []
        while cursor < len(tokens):
            value, line = tokens[cursor]
            if value == '}':
                if not nested:
                    raise ValueError(f'第{line}行多余右括号')
                cursor += 1
                return result
            if value == '{':
                raise ValueError(f'第{line}行存在无名称的块')
            cursor += 1
            if cursor < len(tokens) and tokens[cursor][0] in ('=', '<', '>', '<=', '>=', '!='):
                op = tokens[cursor][0]
                cursor += 1
                if cursor >= len(tokens):
                    raise ValueError(f'第{line}行缺少值')
                rhs, _ = tokens[cursor]
                cursor += 1
                if rhs == '{':
                    rhs = block(True)
                elif rhs == '}':
                    raise ValueError(f'第{line}行值意外结束')
                elif rhs.startswith('"'):
                    rhs = json.loads(rhs)
                result.append(Entry(value, op, rhs, line))
            else:
                result.append(Entry(None, None, json.loads(value) if value.startswith('"') else value, line))
        if nested:
            raise ValueError('文件末尾缺少右括号')
        return result
    return block()


def walk(entries, parents=()):
    for e in entries:
        yield e, parents
        if isinstance(e.value, list):
            yield from walk(e.value, parents + (e.key,))


def field(entries, key, default=None):
    return next((e.value for e in entries if e.key == key), default)


def main(argv=None):
    parser = argparse.ArgumentParser(description='大肥鱼 mod 结构解析与跨文件检查')
    parser.add_argument('--game', help='HOI4 安装目录（默认自动探测）')
    parser.add_argument('--no-report', action='store_true', help='仅输出终端结果，不写入 JSON 报告')
    parser.add_argument('--report', default=None, help='可选：指定 JSON 报告输出路径')
    args = parser.parse_args([] if argv is None else argv)
    errors, notes = [], []
    game = find_game_root(args.game)
    if game is None:
        notes.append('[提示] 未找到 HOI4，跳过原版同名文件、事件库、DLC 与文档比对，原版图标仅核对已知名称。')
    else:
        notes.append('已启用原版同名文件与游戏资料比对。')
    reporter = Reporter()
    validator = Validator(MOD, game, reporter)
    validator.run()
    for item in reporter.items:
        if item.level == '错误':
            errors.append(item.render(MOD).removeprefix('[错误] '))
        elif item.level == '警告':
            notes.append(item.render(MOD))
    notes.append(f'已检查 {len(validator.dds_files)} 个 DDS 文件、{len(validator.gui_controls)} 个 GUI 控件。')
    trees = {}
    for p in MOD.rglob('*'):
        if p.suffix not in ('.txt', '.gui', '.gfx', '.mod'):
            continue
        rel = p.relative_to(MOD).as_posix()
        try:
            source = p.read_text(encoding='utf-8-sig')
            trees[rel] = parse(source)
            if re.search(r'\$[A-Za-z_]+\$', source):
                errors.append(f'{rel}: 首版不能向引擎提交未展开的脚本参数')
        except (ValueError, UnicodeError) as exc:
            errors.append(f'{rel}: {exc}')

    effects = {e.key: e for rel, tree in trees.items() if rel.startswith('common/scripted_effects/') for e in tree}
    triggers = {e.key: e for rel, tree in trees.items() if rel.startswith('common/scripted_triggers/') for e in tree}
    startup = field(field(trees.get('common/decisions/dfy_decisions.txt', []), 'DFY_category', []), 'DFY_start_plan', [])
    startup_gates = field(startup, 'visible', []) + field(startup, 'available', [])
    if not startup or any(e.key in ('has_tech', 'is_debug') for e, _ in walk(startup_gates)):
        errors.append('正式启动决议必须在无前置科技、非debug的新局可见')
    if field(startup, 'cost') != '50':
        errors.append('正式启动费用应为50政治点')
    # Regression: with multiple character roles, country_leader returned a
    # country scope in the SOV engine reproduction and permanently blocked swaps.
    for node in (triggers.get('DFY_switch_current_ok'), effects.get('DFY_switch')):
        if node and any(e.key == 'value' and e.value == 'country_leader' for e, _ in walk(node.value)):
            errors.append('领袖切换不能再依赖异常的 country_leader 动态变量比较')
    for key in ('DFY_switch', 'DFY_start', 'DFY_finish_start'):
        node = effects.get(key)
        calls = list(walk(node.value)) if node else []
        if any(e.key == 'promote_character' or (e.key == 'has_country_flag' and e.value == 'DFY_switch_cooldown') for e, _ in calls):
            errors.append(key + ': 展示开关不得提拔领袖或依赖旧冷却')
    for key in ('DFY_switch',):
        node = effects.get(key)
        if not node:
            errors.append('缺少独立开关：' + key)
    migration = effects.get('DFY_migrate_display_mode')
    if migration and any(e.key in ('DFY_level', 'DFY_skin') for e, _ in walk(migration.value)):
        errors.append('旧档迁移不得重置等级或装扮')
    switch = effects.get('DFY_switch')
    if switch and any(e.key in ('add_ideas', 'remove_ideas', 'swap_ideas', 'add_country_leader_trait', 'remove_country_leader_trait', 'DFY_sync_trait_growth', 'DFY_apply_trait_growth') for e, _ in walk(switch.value)):
        errors.append('展示开关不得改变国家精神或领袖特质')
    for rel, tree in trees.items():
        if any((e.key or '').startswith(('DFY_display_coordination', 'DFY_toggle_coordination', 'DFY_enable_coordination')) or (isinstance(e.value, str) and e.value.startswith(('DFY_display_coordination', 'DFY_coordination_off'))) for e, _ in walk(tree)):
            errors.append('运行脚本仍残留协调支持：' + rel)
    primary_templates = trees.get('history/general/dfy_template.txt', [])
    if any(e.key == 'country_leader' for e, _ in walk(primary_templates)):
        errors.append('新版大肥鱼模板不得带政党/国家领袖职务')
    for rel, tree in trees.items():
        if rel.startswith(('common/scripted_effects/', 'common/scripted_triggers/')):
            keys = [e.key for e in tree]
            if len(keys) != len(set(keys)):
                errors.append(f'{rel}: 重复的效果/触发器定义')
        for e, parents in walk(tree):
            if e.key == 'replace_path':
                errors.append(f'{rel}:{e.line}: 禁止 replace_path')
            if e.key == 'include_invisible' and 'every_character' in parents:
                errors.append(f'{rel}:{e.line}: 本机实测 every_character 不接受 include_invisible')
            if e.key == 'add_advisor_role' and isinstance(e.value, list):
                advisor = field(e.value, 'advisor', [])
                if any(a.key in ('allowed', 'available', 'visible', 'ai_will_do', 'on_add', 'on_remove') for a in advisor):
                    errors.append(f'{rel}:{e.line}: 游戏实测临时顾问岗位不能包含条件或效果块，应由外层入口保护')
            if e.key and e.key.startswith('DFY_') and e.op == '=' and e.value in ('yes', 'no'):
                if e.key not in effects and e.key not in triggers:
                    errors.append(f'{rel}:{e.line}: 未定义调用 {e.key}')
    events = {}
    refs = []
    for rel, tree in trees.items():
        for e, parents in walk(tree):
            if e.key == 'country_event' and isinstance(e.value, list):
                event_id = field(e.value, 'id')
                if rel.startswith('events/') and not parents:
                    if event_id in events:
                        errors.append('重复事件：' + event_id)
                    events[event_id] = e
                elif event_id:
                    refs.append((rel, e.line, event_id))
    for rel, line, event_id in refs:
        if str(event_id).startswith('DFY.') and event_id not in events:
            errors.append(f'{rel}:{line}: 引用不存在的事件 {event_id}')
    template_tree = [e for rel, tree in trees.items() if rel.startswith('history/general/') for e in tree]
    templates = {field(e.value, 'token_base') for e, parents in walk(template_tree) if e.key == 'generate_character'}
    for block in template_tree:
        if field(field(block.value, 'limit', []), 'always') != 'no':
            errors.append('历史模板必须以 always = no 禁止自动执行')
    for rel, tree in trees.items():
        if rel.startswith('common/scripted_effects/'):
            for e, parents in walk(tree):
                if e.key == 'generate_character' and field(e.value, 'token_base') not in templates:
                    errors.append(f'{rel}:{e.line}: 动态生成未引用已注册的历史模板')

    loc_path = MOD / 'localisation/simp_chinese/dfy_l_simp_chinese.yml'
    try:
        raw = loc_path.read_bytes()
    except FileNotFoundError:
        errors.append('缺少简体中文本地化文件')
        raw = b''
    loc = {}
    for line in raw.decode('utf-8-sig').splitlines()[1:]:
        m = re.fullmatch(r'\s+([A-Za-z0-9_.]+):\d+\s+(".*")\s*', line)
        if not m:
            errors.append('本地化行格式无效：' + line[:80])
            continue
        key, value = m.groups()
        if key in loc:
            errors.append('本地化重复：' + key)
        loc[key] = json.loads(value)
    for rel, tree in trees.items():
        for e, parents in walk(tree):
            if e.key in ('title', 'desc', 'tooltip', 'custom_effect_tooltip') and isinstance(e.value, str) and e.value.startswith('DFY_'):
                if e.value not in loc:
                    errors.append(f'{rel}:{e.line}: 未本地化 {e.value}')
            if e.key in ('name', 'title', 'desc') and isinstance(e.value, str) and e.value.startswith('DFY.') and e.value not in loc:
                errors.append(f'{rel}:{e.line}: 未本地化 {e.value}')
    for rel, tree in trees.items():
        if rel.startswith('common/decisions/') and '/categories/' not in rel:
            for category in tree:
                if not isinstance(category.value, list):
                    continue
                for dec in category.value:
                    if dec.key not in loc or dec.key + '_desc' not in loc:
                        errors.append(f'决议缺少名称/描述：{dec.key}')
                    ai = field(dec.value, 'ai_will_do', [])
                    if field(ai, 'factor') != '0':
                        errors.append(f'决议缺少 AI 禁用：{dec.key}')
                    for gate in ('visible', 'available'):
                        if field(field(dec.value, gate, []), 'is_ai') != 'no':
                            errors.append(f'决议 {dec.key} 的 {gate} 缺少玩家限定')

    # Military staff must use their designated slots, never the political cabinet.
    ai_templates = trees.get('history/general/dfy_ai_templates.txt', [])
    ai_nodes = {field(e.value, 'token_base'): e.value for e, _ in walk(ai_templates) if e.key == 'generate_character'}
    expected_ai = {'doubao': ('political_advisor', 150, 'DFY_online'),
                   'qwen': ('political_advisor', 200, 'DFY_compute_done'),
                   'glm': ('political_advisor', 150, 'DFY_compute_done'),
                   'kimi': ('high_command', 150, 'DFY_data_done'),
                   'gpt': ('army_chief', 150, 'DFY_iteration_done'),
                   'claude': ('theorist', 150, 'DFY_iteration_done')}
    for key, (slot, cost, stage) in expected_ai.items():
        prefix = 'DFY_ai_' + key
        node = ai_nodes.get(prefix)
        if not node:
            errors.append('缺少AI同伴模板：' + key)
            continue
        advisor = field(node, 'advisor', [])
        if field(advisor, 'slot') != slot or field(advisor, 'cost') != str(cost):
            errors.append('AI同伴岗位或任命费用不符：' + key)
        gate = field(advisor, 'available', [])
        if field(gate, 'is_ai') != 'no' or not any(e.key == 'has_country_flag' and e.value == stage for e in gate):
            errors.append('AI同伴缺少玩家/阶段任命限制：' + key)
        if key in ('kimi', 'claude') and field(advisor, 'ledger') != 'army':
            errors.append(key + '必须使用陆军分类账')
        effect = effects.get('DFY_connect_ai_' + key)
        calls = list(walk(effect.value)) if effect else []
        if not any(e.key == 'has_country_flag' and e.value == prefix + '_created' for e, _ in calls):
            errors.append('AI同伴缺少重复生成保护：' + key)
    for event_id in ('DFY.2', 'DFY.3', 'DFY.4'):
        node = events.get(event_id)
        if not node or not any(e.key == 'DFY_sync_ai_roster' and e.value == 'yes' for e, _ in walk(node.value)):
            errors.append(event_id + '缺少阶段同伴接入')

    gfx = set()
    for rel, tree in trees.items():
        if rel.endswith('.gfx'):
            for e, parents in walk(tree):
                if e.key == 'spriteType':
                    gfx.add(field(e.value, 'name'))
                    texture = field(e.value, 'texturefile')
                    if texture and not (MOD / texture).is_file():
                        errors.append('纹理缺失：' + texture)
    local_gfx_count = len(gfx)
    gfx.update(native_sprites(game, notes))
    for rel, tree in trees.items():
        for e, parents in walk(tree):
            if isinstance(e.value, str) and e.value.startswith('GFX_'):
                if '$SKIN$' in e.value:
                    for n in range(1, 7):
                        v = e.value.replace('$SKIN$', f'{n:02}')
                        if v not in gfx:
                            errors.append('换装纹理未注册：' + v)
                elif e.key != 'name' and e.value not in gfx:
                    errors.append(f'{rel}:{e.line}: 纹理未注册 {e.value}')

    # Verify project completion hooks using the parsed structure, including inline blocks.
    normal = trees.get('common/decisions/dfy_decisions.txt', [])
    decs = {e.key: e for category in normal if isinstance(category.value, list) for e in category.value}
    expected = {'DFY_expand_compute': 'DFY.2', 'DFY_integrate_data': 'DFY.3', 'DFY_integrate_manual': 'DFY.3',
                'DFY_iterate_protocol': 'DFY.4', 'DFY_singularity': 'DFY.5'}
    for key, expected_event in expected.items():
        dec = decs.get(key)
        if not dec:
            errors.append('任务缺失：' + key)
            continue
        hook = field(dec.value, 'remove_effect', [])
        event = field(hook, 'country_event', [])
        if field(event, 'id') != expected_event:
            errors.append(f'{key}: 完成事件不匹配')
        if not field(dec.value, 'days_remove'):
            errors.append(f'{key}: 缺少运行时间')
    for key in ('DFY_finish_full', 'DFY_finish_controlled'):
        node = effects.get(key)
        calls = [e for e, parents in walk(node.value)] if node else []
        if not any(e.key == 'has_country_flag' and e.value == 'DFY_finalized' for e in calls):
            errors.append(f'{key}: 缺少终章互斥保护')
    # Verify totals after the explicitly approved independent display trait.
    idea_tree = trees.get('common/ideas/dfy_ideas.txt', [])
    idea_nodes = {e.key: e for e, parents in walk(idea_tree) if e.key and (e.key.startswith('DFY_spirit_') or e.key.startswith('DFY_display_coordination'))}
    trait_tree = trees.get('common/country_leader/dfy_traits.txt', [])
    trait_nodes = {e.key: e for e, parents in walk(trait_tree) if e.key in ('DFY_ai_leader_agi', 'DFY_agi_advisor')}
    dyn_tree = trees.get('common/dynamic_modifiers/dfy_ai_trait.txt', [])
    dyn_nodes = {e.key: e for e, parents in walk(dyn_tree) if e.key == 'DFY_ai_trait_agi'}
    totals = {}
    for key, value in [('DFY_spirit_3_full', 'modifier'), ('DFY_ai_trait_agi', None), ('DFY_agi_advisor', None)]:
        node = idea_nodes.get(key) or trait_nodes.get(key) or dyn_nodes.get(key)
        if not node:
            errors.append('缺少加成定义：' + key)
            continue
        children = field(node.value, value, []) if value else node.value
        for child in children:
            try:
                totals[child.key] = totals.get(child.key, 0.0) + float(child.value)
            except (ValueError, TypeError):
                pass
    for key, expected_value in {'research_speed_factor': .60, 'industrial_capacity_factory': .50,
        'production_speed_buildings_factor': .35, 'army_attack_factor': .15, 'army_defence_factor': .15,
        'army_org_factor': .10, 'conscription_factor': .25, 'political_power_gain': .90,
        'stability_factor': .20, 'war_support_factor': .25, 'planning_speed': .60,
        'production_factory_efficiency_gain_factor': .40, 'max_planning_factor': .20,
        'consumer_goods_factor': -.15, 'production_factory_max_efficiency_factor': .20}.items():
        if abs(totals.get(key, 0) - expected_value) > .000001:
            errors.append(f'当前强力档总量不符：{key}，实际 {totals.get(key)}，预期 {expected_value}')

    notes.append(f'已解析 {len(trees)} 个脚本文件（含描述文件）、{len(loc)} 项本地化、{len(events)} 个事件、{len(refs)} 处事件调用、{local_gfx_count} 个模组纹理注册。')
    milestone_tree = trees.get('common/ideas/dfy_open_source.txt', [])
    milestone = field(field(field(milestone_tree, 'ideas', []), 'country', []), 'DFY_open_source_victory', [])
    first_totals = dict(totals)
    for child in field(milestone, 'modifier', []):
        first_totals[child.key] = first_totals.get(child.key, 0.0) + float(child.value)
    for key, expected in {'research_speed_factor': .70, 'industrial_capacity_factory': .60,
                          'production_speed_buildings_factor': .40, 'production_factory_max_efficiency_factor': .25}.items():
        if abs(first_totals.get(key, 0) - expected) > .000001:
            errors.append('AGI首发满配总量不符：' + key)
    notes.append('五步事件闭合；强化版满配叠加首发精神后的科研70%、工厂产出60%、建造40%、效率上限25%核对通过。' if not errors else '存在需要处理的问题。')
    result = {'passed': not errors, 'errors': errors, 'notes': notes, 'engine_tested': False, 'full_route_totals': totals, 'agi_first_full_route_totals': first_totals}
    if args.report and not args.no_report:
        out = Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('\n'.join(notes))
    for error in errors:
        print('[错误] ' + error)
    print('结构检查：' + ('通过' if not errors else '失败') + '；游戏运行行为另行验证。')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
