"""Select hosting by numeric cost and verify consumption, never by text colour."""
import json
import re
import time
from maa.custom_action import CustomAction
from collab_activity import ContextController, _capture

plans={}
RESOURCES = ('GoldByEnergy', 'IronByEnergy', 'GravelByEnergy')
_retry = {}
_daily_shortfall = set()


def device_key(context):
    tasker = getattr(context, 'tasker', None)
    controller = getattr(tasker, 'controller', None)
    return getattr(controller, 'uuid', None)


def daily_shortfall(context, missing):
    device = device_key(context)
    if missing and device in _retry:
        _daily_shortfall.add(device)
    else:
        _daily_shortfall.discard(device)


def exhaust_mode(context):
    steps = context.get_node_data('StartAutoPage')['next']
    if len(steps) != 1:
        return False
    step = steps[0]
    return (step.get('name') if isinstance(step, dict) else step) == 'InputExhaustEnergyCount'


def begin_energy(context):
    # Preserve the actual queue's choice. The reward task has different overrides.
    device = device_key(context)
    _retry.pop(device, None)
    _daily_shortfall.discard(device)
    if not device or not exhaust_mode(context) or context.get_node_data('Energy').get('attach', {}).get('retry'):
        return
    enabled = [key for key in RESOURCES if context.get_node_data(key)['enabled']]
    if len(enabled) == 1 and not context.get_node_data('PigByEnergy')['enabled']:
        _retry[device] = (time.monotonic(), enabled[0])


def take_energy_retry(context):
    device = device_key(context)
    if device not in _daily_shortfall:
        return None
    _daily_shortfall.discard(device)
    item = _retry.pop(device, None)
    if not item or time.monotonic() - item[0] > 3600:
        return None
    return {'Energy': {'attach': {'retry':True}},
            **{key: {'enabled':key == item[1]} for key in (*RESOURCES,'PigByEnergy')},
            'StartAutoPage': {'next':['InputExhaustEnergyCount']}}


SUPPORTED_STAMINA_LIMITS = (300, 600)
MAX_STORED_STAMINA = 2 * max(SUPPORTED_STAMINA_LIMITS)
MAX_BATCH_COUNT = 300
COLLECTION_UNIT = 5


def valid_balance(remaining, maximum):
    return maximum in SUPPORTED_STAMINA_LIMITS and 0 <= remaining <= 2 * maximum


def valid_stamina_cost(cost, available):
    # Hosting dialogs show cost/current, not current/natural cap.
    return 0 < cost <= available <= MAX_STORED_STAMINA


def wait_seconds(plan):
    # Allow travel/setup and four seconds per collection, capped below the Agent timeout.
    return min(1080, 90 + 4 * (plan['cost'] // plan['unit']))


def round_paid(plan, remaining):
    # At most three regenerated points, never mistake no change for a paid round.
    spent = plan['before'] - remaining
    return max(1, plan['cost'] - 3) <= spent <= plan['cost']


def finished(plan, remaining):
    if not plan['cost']:
        return plan['all'] and remaining < plan['unit']
    if not round_paid(plan, remaining):
        return False
    return remaining < plan['unit'] if plan['all'] else plan.get('pending', 0) == 0

def set_count(context,controller,count):
    if not controller.post_click(360,765).wait().succeeded: return False
    if not controller.post_press_key(123).wait().succeeded: return False
    for _ in range(8):
        if not controller.post_press_key(67).wait().succeeded: return False
    if not controller.post_input_text(str(count)).wait().succeeded: return False
    time.sleep(0.3)
    detail=context.run_recognition('EnergyKeyboardDone',_capture(controller))
    if not detail or not detail.hit:
        raise RuntimeError('未识别到次数输入确认按钮，不猜测点击')
    box=detail.box
    if not controller.post_click(box.x+box.w//2,box.y+box.h//2).wait().succeeded: return False
    time.sleep(0.6)
    return True

def read_ratio(context,frame,node):
    detail=context.run_recognition(node,frame)
    results=getattr(detail,'all_results',[]) if detail else []
    pairs=[]
    for result in results:
        text=re.sub(r'\s+','',str(getattr(result,'text','')))
        match=re.fullmatch(r'(\d{1,5})[/／](\d{1,5})',text)
        if match: pairs.append(tuple(map(int,match.groups())))
    if len(set(pairs))!=1:
        raise RuntimeError('无法唯一识别体力数字，停止而非猜测')
    return pairs[0]


def read_slider(context, frame):
    detail = context.run_recognition('EnergyCollectCount', frame)
    if not detail or not detail.hit:
        return None
    values = set()
    for item in detail.filtered_results:
        if re.fullmatch(r'[采採]集次数\s*0', item.text):
            values.add((0,0))
            continue
        match = re.fullmatch(r'[采採]集次数\s*(\d{1,3})[/／](\d{1,3})', item.text)
        if match:
            values.add(tuple(map(int, match.groups())))
    if len(values) != 1:
        raise RuntimeError('未能唯一识别新版采集次数')
    return *values.pop(), detail.box


def choose_slider(context, controller, frame, slider, fixed_count):
    count, limit, box = slider
    cost, available = read_ratio(context, frame, 'EnergyCostNumbers')
    if count == limit == 0:
        if cost != 0 or not 0 <= available < COLLECTION_UNIT:
            raise RuntimeError('零次采集与预计消耗或剩余体力不符')
        time.sleep(.4)
        fresh = _capture(controller)
        confirmed = read_slider(context,fresh)
        if (not confirmed or confirmed[:2] != (0,0) or
                read_ratio(context,fresh,'EnergyCostNumbers') != (0,available)):
            raise RuntimeError('零次采集或剩余体力读数发生变化')
        return 0, COLLECTION_UNIT, available
    if not 0 < count <= MAX_BATCH_COUNT or cost <= 0 or cost % count or available > MAX_STORED_STAMINA:
        raise RuntimeError('新版托管的次数和预计消耗不一致')
    unit = cost // count
    affordable = available // unit
    if limit == affordable == 0 and count == 1 and fixed_count is None:
        return 0, unit, available
    if not 0 < count <= limit <= min(affordable, MAX_BATCH_COUNT):
        raise RuntimeError(f'次数上限与体力不符：上限{limit}次，体力可用{affordable}次')
    if fixed_count is not None and not 1 <= fixed_count <= affordable:
        raise RuntimeError(f'当前体力只够托管{affordable}次，设置为{fixed_count}次')
    target = limit if fixed_count is None else min(fixed_count, limit)
    while count != target and target > 0:
        take_max = target == limit
        x = 597 if take_max else 542 if target > count else 125
        expected = target if take_max else count + (1 if target > count else -1)
        if not controller.post_click(x, box.y + box.h + 31).wait().succeeded:
            raise RuntimeError('新版次数控件点击失败')
        time.sleep(.45)
        frame = _capture(controller)
        next_slider = read_slider(context, frame)
        if not next_slider or next_slider[:2] != (expected, limit):
            raise RuntimeError(f'新版次数控件未确认调整至{expected}次')
        count, _, box = next_slider
    if target:
        cost, current = read_ratio(context, frame, 'EnergyCostNumbers')
        if cost != target * unit or cost > current or not available <= current <= min(available+3, MAX_STORED_STAMINA):
            raise RuntimeError(f'新版托管预计消耗复核失败：{cost}/{current}，目标{target}次')
        available = current
    return target, unit, available


class EnergySelectAll(CustomAction):
    def run(self,context,argv):
        task_id=argv.task_detail.task_id
        plans.pop(task_id,None)
        try:
            options = json.loads(getattr(argv, 'custom_action_param', None) or 'null') or {}
            fixed = options.get('count')
            if fixed is not None:
                if not re.fullmatch(r'[1-9][0-9]{0,2}', str(fixed)) or int(fixed) > 300:
                    raise RuntimeError('固定次数应为1到300的整数')
                fixed = int(fixed)
            controller=ContextController(context)
            frame = _capture(controller)
            slider = read_slider(context, frame)
            if slider:
                count, unit, available = choose_slider(context, controller, frame, slider, fixed)
                plans[task_id] = {'before': available, 'unit': unit, 'cost': count * unit,
                                  'all': fixed is None, 'pending': 0 if fixed is None else fixed-count}
                print(f'[体力复核] 新版托管已确认{count}次，预计消耗{count * unit}/{available}', flush=True)
                if count == 0:
                    print(f'[体力复核] 仅剩{available}点，不足单次{unit}点，跳过托管',flush=True)
                    plans[task_id]['all'] = True
                    if not context.override_next(argv.node_name,['EnergyReturnToMain']):
                        raise RuntimeError('无法结束体力不足的任务')
                return True
            if not set_count(context,controller,1): return False
            unit,available=read_ratio(context,_capture(controller),'EnergyCostNumbers')
            if unit<=0 or available>MAX_STORED_STAMINA: raise RuntimeError('体力数据超出范围')
            if fixed and fixed*unit>available:
                raise RuntimeError('体力不足以完成固定次数')
            plans[task_id]={'before':available,'unit':unit,'cost':0,'all':fixed is None}
            if unit>available:
                print(f'[体力复核] 当前{available}，单次需{unit}，不启动托管',flush=True)
                ok=context.override_pipeline({'EnergyExhaustProceed':{'next':['EnergyReturnToMain']}})
                if not ok: plans.pop(task_id,None)
                return ok
            count=fixed or available//unit
            if count > MAX_BATCH_COUNT:
                raise RuntimeError('输入框次数超过安全范围')
            # Input directly, then prove the displayed total cost, rather than
            # increasing until a red pixel appears (or touching purchase controls).
            if not set_count(context,controller,count):
                plans.pop(task_id,None)
                return False
            cost,current=read_ratio(context,_capture(controller),'EnergyCostNumbers')
            if current<cost or cost!=unit*count or not available<=current<=min(available+3, MAX_STORED_STAMINA):
                raise RuntimeError(f'次数输入未生效或余量不符：{cost}/{current}，目标{count}次')
            plans[argv.task_detail.task_id].update(cost=cost)
            print(f'[体力复核] 已确认{count}次，预计消耗{cost}/{current}',flush=True)
            return True
        except Exception as error:
            plans.pop(task_id,None)
            print(f'[体力复核] 选择失败：{error}',flush=True)
            return False

class EnergyRecordPlan(CustomAction):
    def run(self,context,argv):
        try:
            cost,available=read_ratio(context,_capture(ContextController(context)),'EnergyCostNumbers')
            plan=plans.get(argv.task_detail.task_id)
            if (not plan or cost != plan['cost'] or not valid_stamina_cost(cost, available)
                    or not plan['before']<=available<=plan['before']+3):
                raise RuntimeError('托管次数、费用或体力与选择时不符')
            plan['before']=available
            return True
        except Exception as error:
            print(f'[体力复核] 启动前未取得消耗依据：{error}',flush=True)
            return False

class EnergyVerifyConsumption(CustomAction):
    def run(self,context,argv):
        try:
            plan=plans.get(argv.task_detail.task_id)
            if not plan: raise RuntimeError('没有本轮启动前的体力记录')
            remaining,maximum=read_ratio(context,_capture(ContextController(context)),'EnergyMainNumbers')
            if not valid_balance(remaining,maximum):
                raise RuntimeError('主界面体力上限无法确认')
            if not finished(plan, remaining):
                raise RuntimeError(f'实际消耗或剩余次数不符：{plan["before"]}→{remaining}，计划{plan["cost"]}')
            print(f'[体力复核] 实际体力{plan["before"]}→{remaining}，消耗复核通过',flush=True)
            if plan['all']:
                _retry.pop(device_key(context), None)
            plans.pop(argv.task_detail.task_id,None)
            return True
        except Exception as error:
            print(f'[体力复核] 未完成：{error}',flush=True)
            return False


class EnergyWaitConsumption(CustomAction):
    def recover_running(self, context, controller):
        if not exhaust_mode(context) or context.get_node_data('PigByEnergy')['enabled']:
            raise RuntimeError('已有托管无法确认固定次数或战斗计划，不追加消耗')
        panel = _capture(controller)
        running = context.run_recognition('EndAutoPage', panel)
        if not running or not running.hit:
            idle = context.run_recognition('StartAutoPage', panel)
            if idle and idle.hit:
                return None
            raise RuntimeError('未确认现有托管状态')
        cost, available = read_ratio(context, panel, 'EnergyCostNumbers')
        if not valid_stamina_cost(cost, available) or cost % COLLECTION_UNIT:
            raise RuntimeError('现有托管消耗与采集单价不符')
        # Close the overlay outside the dialog, never press End Hosting.
        if not controller.post_click(358,1077).wait().succeeded:
            raise RuntimeError('无法收起托管面板')
        time.sleep(1)
        print(f'[体力复核] 已接管运行中的采集，预计消耗{cost}/{available}', flush=True)
        return dict(before=available, cost=cost, unit=COLLECTION_UNIT, all=True, pending=0)

    def resume_idle_collection(self, context, controller, frame, remaining, plan):
        gear = context.run_recognition('AutoButton', frame)
        if not gear or not gear.hit:
            return False
        box = gear.box
        if not controller.post_click(box.x + box.w//2, box.y + box.h//2).wait().succeeded:
            raise RuntimeError('无法打开托管面板复核')
        time.sleep(.8)
        panel = _capture(controller)
        running = context.run_recognition('EndAutoPage', panel)
        if running and running.hit:
            if not controller.post_click(358, 1077).wait().succeeded:
                raise RuntimeError('无法关闭运行中的托管面板')
            return False
        start = context.run_recognition('StartAutoPage', panel)
        slider = read_slider(context, panel)
        if not start or not start.hit or not slider:
            raise RuntimeError('无法确认托管已结束，停止补采集')
        requested = None if plan['all'] else plan['pending']
        count, unit, available = choose_slider(context, controller, panel, slider, requested)
        if count < 1 or unit != plan['unit'] or not remaining <= available <= remaining + 3:
            raise RuntimeError('补采集前的体力和单次消耗不一致')
        confirmed = _capture(controller)
        start = context.run_recognition('StartAutoPage', confirmed)
        selection = read_slider(context, confirmed)
        cost, current = read_ratio(context, confirmed, 'EnergyCostNumbers')
        if (not start or not start.hit or not selection or selection[:2] != (count, slider[1])
                or cost != count * unit or not available <= current <= min(remaining+3, MAX_STORED_STAMINA)):
            raise RuntimeError('未再次确认托管按钮、次数和预计消耗')
        box = start.box
        if not controller.post_click(box.x + box.w//2, box.y + box.h//2).wait().succeeded:
            raise RuntimeError('补采集托管未启动')
        plan.update(before=current, cost=cost, pending=0 if requested is None else requested-count)
        print(f'[体力复核] 上轮托管已结束，剩{current}点，本轮采集{count}次', flush=True)
        return True

    def run(self,context,argv):
        plan=plans.get(argv.task_detail.task_id)
        if not plan and getattr(argv, 'node_name', '') == 'EnergyAdoptRunning':
            try:
                plan = self.recover_running(context, ContextController(context))
                if plan is None:
                    # Hosting ended while opening the panel. Re-enter count selection.
                    return context.override_next(argv.node_name, ['StartAutoPage'])
                plans[argv.task_detail.task_id] = plan
            except (RuntimeError, KeyError, AttributeError) as error:
                print(f'[体力复核] 无法接管：{error}', flush=True)
                return False
        if not plan:
            return False
        if plan['cost']==0:
            return True
        controller = ContextController(context)
        started = time.monotonic()
        hard_stop = started + 1100
        deadline = started + wait_seconds(plan)
        last_remaining = None
        unchanged = 0
        print(f'[体力复核] 本轮最多等待{wait_seconds(plan)}秒',flush=True)
        while time.monotonic()<deadline:
            if getattr(getattr(context,'tasker',None),'stopping',False):
                return False
            try:
                frame = _capture(controller)
                remaining,maximum=read_ratio(context,frame,'EnergyMainNumbers')
                if not valid_balance(remaining, maximum):
                    raise RuntimeError('体力读数超出支持范围')
                if finished(plan, remaining):
                    print('[体力复核] 已达到计划消耗，才允许返回主界面',flush=True)
                    return True
                if plan['before'] - remaining > plan['cost']:
                    raise RuntimeError('扣减超出本轮计划')
                print(f'[体力复核] 采集未结束，当前剩{remaining}，继续等待不切页',flush=True)
            except RuntimeError:
                last_remaining, unchanged = None, 0
                print('[体力复核] 暂未读到体力，继续等待，不点击返回',flush=True)
                time.sleep(10)
                continue
            unchanged = unchanged + 1 if remaining == last_remaining else 0
            last_remaining = remaining
            paid = round_paid(plan, remaining)
            # Partial rounds may be resumed only in exhaust mode. Fixed counts
            # require a confirmed full batch before consuming any further quota.
            if (remaining >= plan['unit'] and remaining <= plan['before']
                    and (paid or (plan['all'] and unchanged >= 3
                                   and remaining > plan['before'] - plan['cost']))):
                try:
                    resumed = self.resume_idle_collection(context, controller, frame, remaining, plan)
                    unchanged = 0
                    if resumed:
                        last_remaining = None
                        deadline = min(hard_stop, time.monotonic() + wait_seconds(plan))
                except RuntimeError as error:
                    print(f'[体力复核] {error}', flush=True)
                    return False
            time.sleep(10)
        print('[体力复核] 等待超时，未确认采集完成，不切页',flush=True)
        return False
