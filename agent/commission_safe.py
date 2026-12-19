"""Free-only commission submissions with per-operation counter verification."""
import re,time,json
import numpy as np
from types import SimpleNamespace
from maa.custom_action import CustomAction
from collab_activity import ContextController,_capture
from navigation_guard import click_box, locate
from energy_verified import read_ratio, valid_stamina_cost, valid_balance, COLLECTION_UNIT


def wait_for_hosting(ctx, controller, total, attempts, collect):
    # Keep the original minimum for combat. Allow longer routes and a bounded
    # extension when the map counter is still advancing near the deadline.
    started = time.monotonic()
    budget = min(480, max(180, 90 + attempts * 15))
    deadline = started + budget
    peak, dialogue_steps = -1, 0
    low_since = None
    print(f'[委托] 本轮预计等待上限{budget}秒，按实际进度调整',flush=True)
    while time.monotonic() < deadline:
        time.sleep(3)
        frame = _capture(controller)
        dialogue = locate(ctx, 'Chat', frame)
        if dialogue:
            low_since = None
            dialogue_steps += 1
            if dialogue_steps > 12 or not click_box(controller, dialogue):
                raise RuntimeError('委托地图剧情未能推进')
            continue
        try:
            progress, maximum, gear = map_tracker(ctx,frame)
        except RuntimeError:
            low_since = None
            continue
        if maximum != total or progress < peak:
            low_since = None
            continue
        if progress == total:
            return gear
        now = time.monotonic()
        if progress > peak:
            peak, low_since = progress, None
            deadline = min(started+600, max(deadline, now+75))
            print(f'[委托] 当前进度 {progress}/{total}',flush=True)
        if not collect:
            continue
        try:
            remaining, cap = read_ratio(ctx,frame,'EnergyMainNumbers')
        except RuntimeError:
            low_since = None
            continue
        if not valid_balance(remaining,cap) or remaining >= COLLECTION_UNIT:
            low_since = None
        elif low_since is None:
            low_since = now
        elif now-low_since >= 15:
            raise RuntimeError(f'体力不足：剩{remaining}点，采集需{COLLECTION_UNIT}点，'
                               f'进度{progress}/{total}未完成，保留委托，不取消托管')
    raise RuntimeError(f'托管超时，进度{peak if peak>=0 else "未知"}/{total}，不切换页面')

def rect(box):
    return (box.x,box.y,box.w,box.h) if hasattr(box,'x') else tuple(box)

def count_from_text(value):
    matches=re.findall(r'(?<!\d)([0-4])\s*[/／]\s*4(?!\d)',value)
    if len(matches)!=1:raise RuntimeError('免费次数无法确认')
    return int(matches[0])

def read_commission_progress(ctx, frame, node, pipeline_override=None, *, fallback_override=None):
    """Read progress even when OCR includes the nearby progress label."""
    detail=ctx.run_recognition(node,frame,pipeline_override) if pipeline_override else ctx.run_recognition(node,frame)
    pairs=[]
    for result in getattr(detail,'all_results',[]) if detail else []:
        value=re.sub(r'\s+','',str(getattr(result,'text','')))
        if node == 'CommissionMapProgress':
            value = re.sub(r'[.．。]$', '', value)
        match=re.fullmatch(r'(?:(?:当前数量|击杀数量|数量|量)[:：]?)?(\d{1,2})[/／](\d{1,2})',value)
        if match:pairs.append(tuple(map(int,match.groups())))
    if not pairs and fallback_override is not None:
        return read_commission_progress(ctx, frame, node, fallback_override)
    if len(set(pairs))!=1:raise RuntimeError('委托进度无法唯一识别')
    return pairs[0]

def map_tracker(ctx, frame):
    gear = locate(ctx, 'CommissionMapGear', frame)
    if not gear:
        raise RuntimeError('未识别到地图委托托管齿轮')
    x, y, width, height = rect(gear.box)
    center = x + width // 2, y + height // 2
    node = 'CommissionMapProgress'
    override = {node: {'recognition': {'param': {'roi': [93, center[1] - 19, 54, 39]}}}}
    # A tighter vertical crop keeps the slash from being read as a digit.
    fallback = {node: {'recognition': {'param': {'roi': [93, center[1] - 14, 54, 27]}}}}
    done, total = read_commission_progress(ctx, frame, node, override, fallback_override=fallback)
    if not 0 <= done <= total <= 20 or total == 0:
        raise RuntimeError(f'地图委托进度不合理：{done}/{total}')
    return done, total, center

def all_results(detail):
    return getattr(detail,'filtered_results',[]) if detail else []

def visual_bounty_banners(frame):
    """Detect the wide gold bounty banner even when OCR misses its text."""
    found=[]
    for x in (23,385):
        patch=frame[155:1110,x:x+125,:3].astype(np.int16)
        b,g,r=patch[:,:,0],patch[:,:,1],patch[:,:,2]
        gold=(r>165)&(g>110)&(r>b+35)&(g>b+20)
        rows=np.mean(gold,axis=1)>.55
        start=None
        for i,on in enumerate(list(rows)+[False]):
            if on and start is None:start=i
            elif not on and start is not None:
                if 10<=i-start<=35:found.append(SimpleNamespace(box=(x,155+start,125,i-start),text='重金悬赏'))
                start=None
    return found

def has_bounty_badge(title, badges):
    """A bounty banner sits immediately above its card title, not in artwork."""
    tx,ty,_,_=rect(title.box)
    # Real banners start about 37–41 px above their title.  The previous
    # row's yellow Submit button can be clipped at y=155 and sit ~64 px
    # above the next row's title; it must not be treated as a bounty.
    return any((rect(b.box)[0]<360)==(tx<360) and 20<=ty-rect(b.box)[1]<=55 for b in badges)

def bounty_badges(ctx, frame):
    text=all_results(ctx.run_recognition('CommissionBounty',frame))
    visual=visual_bounty_banners(frame)
    return [SimpleNamespace(box=b.box,text=getattr(b,'text',''),source='ocr') for b in text]+[
        SimpleNamespace(box=b.box,text=getattr(b,'text',''),source='visual') for b in visual]

def verify_bounty_consistency(titles, badges):
    """Never choose a normal card if OCR and the banner detector disagree."""
    for title in titles:
        text=has_bounty_badge(title,[b for b in badges if getattr(b,'source',None)=='ocr'])
        visual=has_bounty_badge(title,[b for b in badges if getattr(b,'source',None)=='visual'])
        if text!=visual:raise RuntimeError('重金标识识别不一致，停止以保留免费次数')

def confirm_current_choice(kind, x, y, title, titles, buttons, badges):
    """Identify the same card on the current frame and click its current button.

    A list can still move after a scan.  A modest displacement is acceptable
    only when the card's column, title and bounty marker remain consistent;
    ambiguous matches must never be clicked.
    """
    matches=[]
    for button in buttons:
        bx,by,bw,bh=rect(button.box)
        cx,cy=bx+bw//2,by+bh//2
        if not 450<=by<=1110 or (bx<360)!=(x<360):continue
        if abs(cx-x)>60 or abs(cy-y)>80:continue
        matching_titles=[t for t in titles if str(t.text)==title
            and (rect(t.box)[0]<360)==(bx<360)
            and 210<by-rect(t.box)[1]<350]
        if len(matching_titles)!=1:continue
        if has_bounty_badge(matching_titles[0],badges)!=('重金' in kind):continue
        matches.append((cx,cy))
    if len(matches)!=1:raise RuntimeError('委托按钮或卡片发生变化，无法唯一确认')
    return matches[0]

def commission_buttons(title, buttons):
    tx, ty, _, _ = rect(title.box)
    return [
        button for button in buttons
        if (rect(button.box)[0] < 360) == (tx < 360)
        and 450 <= rect(button.box)[1] <= 1110
        and 210 < rect(button.box)[1] - ty < 350
    ]


def commission_choice(title, button, badges, *, travel):
    bounty = has_bounty_badge(title, badges)
    if travel:
        kind = '前往重金' if bounty else '前往普通'
    else:
        kind = '重金悬赏' if bounty else '普通委托'
    x, y, width, height = rect(button.box)
    return kind, x + width // 2, y + height // 2, str(title.text)


def first_commission_choice(titles, submits, forwards, badges):
    if not titles:
        raise RuntimeError('未识别到列表顶部的委托卡片')

    # The bounty banner pushes the title down within its row.
    top = min(rect(title.box)[1] for title in titles)
    left_cards = [
        title for title in titles
        if rect(title.box)[0] < 360 and rect(title.box)[1] <= top + 55
    ]
    if len(left_cards) != 1:
        raise RuntimeError('无法唯一确认列表左上第一张委托卡片')
    title = left_cards[0]
    submit_buttons = commission_buttons(title, submits)
    forward_buttons = commission_buttons(title, forwards)
    if len(submit_buttons) + len(forward_buttons) != 1:
        raise RuntimeError('第一张委托卡片的操作无法唯一确认')
    buttons = forward_buttons or submit_buttons
    return commission_choice(title, buttons[0], badges, travel=bool(forward_buttons))


class CommissionSafe(CustomAction):
    def after_submission(self,ctx,controller,before):
        """Wait for the counter; close only the observed affinity popup."""
        deadline=time.monotonic()+25
        while time.monotonic()<deadline:
            frame=_capture(controller)
            if locate(ctx,'CommissionAffinityPopup',frame) and locate(ctx,'CommissionClosePopupHint',frame):
                if not controller.post_click(360,1125).wait().succeeded:raise RuntimeError('关闭好感度提示失败')
                time.sleep(.8)
                continue
            if locate(ctx,'CommissionTitle',frame):
                try:after=self.counter(ctx,frame)
                except RuntimeError:time.sleep(.5);continue
                if after==before-1:return after
                if after!=before:raise RuntimeError('提交后免费次数变化异常')
            time.sleep(.5)
        raise RuntimeError('提交后未能确认免费次数，停止以免重复提交')

    def counter(self,ctx,frame):
        if not locate(ctx,'CommissionTitle',frame):raise RuntimeError('未确认委托页面或出现弹窗')
        result=ctx.run_recognition('CommissionCount',frame)
        return count_from_text(' '.join(str(getattr(r,'text','')) for r in all_results(result)))

    def scan(self, ctx, controller, test_title=None):
        # Stop resetting as soon as the list is already at its top.
        frame = _capture(controller)
        self.counter(ctx, frame)
        for _ in range(5):
            before = frame[160:1120:8, 30:690:8, :3].astype(float)
            if not controller.post_swipe(360, 330, 360, 1030, 350).wait().succeeded:
                raise RuntimeError('委托列表回顶滑动失败')
            time.sleep(1.5)
            frame = _capture(controller)
            self.counter(ctx, frame)
            after = frame[160:1120:8, 30:690:8, :3].astype(float)
            if np.abs(before - after).mean() < 4:
                break
        else:
            raise RuntimeError('无法确认委托列表已回到顶部')

        # The normal queue only reads the first card. The map-only test can
        # scroll further to find a card of its explicitly requested type.
        for _ in range(18 if test_title else 1):
            titles = all_results(ctx.run_recognition('CommissionCardTitle', frame))
            badges = bounty_badges(ctx, frame)
            verify_bounty_consistency(titles, badges)
            forwards = all_results(ctx.run_recognition('CommissionForward', frame))
            if not test_title:
                submits = all_results(ctx.run_recognition('CommissionSubmit', frame))
                return first_commission_choice(titles, submits, forwards, badges)

            visible = [title for title in titles if str(title.text).startswith(test_title)]
            for title in visible:
                button = commission_buttons(title, forwards)
                if len(button) == 1:
                    return commission_choice(title, button[0], badges, travel=True)
            if not controller.post_swipe(360, 970, 360, 600, 400).wait().succeeded:
                raise RuntimeError('委托测试列表滚动失败')
            time.sleep(1.5)
            frame = _capture(controller)
            self.counter(ctx, frame)
        raise RuntimeError('未找到可测试的地图委托')

    def run(self,context,argv):
        controller=ContextController(context)
        try:
            options=json.loads((argv.custom_action_param if argv else '') or '{}') or {}
            if not isinstance(options,dict):raise RuntimeError('委托参数格式无效')
            quota=options.get('count',4)
            if isinstance(quota,bool) or not isinstance(quota,int) or not 0<=quota<=4:
                raise RuntimeError('委托处理次数必须为0至4')
            test_map=options.get('test_map') is True
            test_title=options.get('test_title')
            if test_title and (not test_map or test_title not in ('收集','清理')):raise RuntimeError('非法测试筛选')
            if quota==0 and not test_map:
                print('[委托] 今日目标设置为0次，跳过',flush=True)
                recovery=context.run_task('NavigationRecovery');return bool(recovery and recovery.status.succeeded)
            for _ in range(8):
                before=self.counter(context,_capture(controller));time.sleep(.3)
                if self.counter(context,_capture(controller))!=before:raise RuntimeError('免费次数读数不稳定')
                done_today=4-before
                if not test_map and done_today>=quota:
                    print(f'[委托] 今日已完成 {done_today}/{quota} 次，达到目标；未使用卷轴',flush=True)
                    recovery=context.run_task('NavigationRecovery');return bool(recovery and recovery.status.succeeded)
                kind,x,y,title=self.scan(context,controller,test_title=test_title)
                frame=_capture(controller)
                if self.counter(context,frame)!=before:raise RuntimeError('提交前次数发生变化')
                if kind.startswith('前往'):
                    if not title.startswith(('清理','消灭','收集')):raise RuntimeError('委托类型尚未验证，停止')
                    self.travel(context,controller,x,y,title,kind)
                    if test_map:
                        print('[委托测试] 地图委托完成，仅测试一次，未提交和消耗卷轴',flush=True)
                        return True
                    continue
                if test_map:raise RuntimeError('测试模式只允许前往地图，禁止提交')
                buttons=all_results(context.run_recognition('CommissionSubmit',frame))
                titles=all_results(context.run_recognition('CommissionCardTitle',frame))
                badges=bounty_badges(context,frame)
                verify_bounty_consistency(titles,badges)
                x,y=confirm_current_choice(kind,x,y,title,titles,buttons,badges)
                print(f'[委托] {kind}：{title}；提交可能消耗任务要求的材料，剩余免费次数 {before}/4',flush=True)
                if not controller.post_click(x,y).wait().succeeded:raise RuntimeError('提交失败')
                after=self.after_submission(context,controller,before)
                if after!=before-1:raise RuntimeError('提交后免费次数未按预期减少，停止')
                done_today=4-after
                print(f'[委托] 今日已完成 {done_today}/{quota} 次',flush=True)
                if done_today>=quota:
                    recovery=context.run_task('NavigationRecovery');return bool(recovery and recovery.status.succeeded)
            raise RuntimeError('达到委托处理次数上限')
        except Exception as e:
            print(f'[委托] 停止：{e}；未使用卷轴或购买',flush=True);return False

    def wait(self,ctx,controller,node,seconds=12):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            hit=locate(ctx,node,_capture(controller))
            if hit:return hit
            time.sleep(.5)
        raise RuntimeError('未识别页面：'+node)

    def travel(self,ctx,controller,x,y,title,kind):
        frame=_capture(controller)
        forwards=all_results(ctx.run_recognition('CommissionForward',frame))
        titles=all_results(ctx.run_recognition('CommissionCardTitle',frame))
        badges=bounty_badges(ctx,frame)
        verify_bounty_consistency(titles,badges)
        x,y=confirm_current_choice(kind,x,y,title,titles,forwards,badges)
        if not controller.post_click(x,y).wait().succeeded:raise RuntimeError('前往点击失败')
        if title.startswith('收集'):
            # The other button synthesizes AND submits, potentially consuming a
            # scroll. Always choose acquisition, then verify the map prompt.
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                frame = _capture(controller)
                if locate(ctx, 'CommissionMapConfirm', frame):
                    break
                acquire = locate(ctx, 'CommissionAcquireChoice', frame)
                if acquire:
                    if not click_box(controller, acquire):
                        raise RuntimeError('前往获取失败')
                    break
                time.sleep(.5)
            else:
                raise RuntimeError('未识别前往获取或地图确认页面')
        self.wait(ctx,controller,'CommissionMapConfirm')
        if not controller.post_click(493,737).wait().succeeded:raise RuntimeError('前往确认失败')
        time.sleep(2)
        deadline = time.monotonic() + 25
        dialogue_steps = 0
        while True:
            frame = _capture(controller)
            dialogue = locate(ctx, 'Chat', frame)
            if dialogue:
                dialogue_steps += 1
                if dialogue_steps > 12 or time.monotonic() >= deadline or not click_box(controller, dialogue):
                    raise RuntimeError('进入委托地图后未能完成剧情')
                print('[委托] 已推进进图剧情，继续识别进度栏', flush=True)
                time.sleep(.8)
                continue
            try:
                map_progress, map_total, gear = map_tracker(ctx, frame)
                break
            except RuntimeError as error:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f'到达委托地图后未确认进度栏：{error}') from error
                time.sleep(.5)
        print(f'[委托] 已确认地图进度 {map_progress}/{map_total}', flush=True)
        collect=title.startswith('收集')
        heading = 'CommissionCollectHostTitle' if collect else 'CommissionHostTitle'
        if not controller.post_click(*gear).wait().succeeded:
            raise RuntimeError('打开委托托管失败')
        try:
            self.wait(ctx, controller, heading, 5)
        except RuntimeError:
            frame = _capture(controller)
            if locate(ctx, 'CommissionCollectHostTitle', frame) or locate(ctx, 'CommissionHostTitle', frame):
                raise RuntimeError('委托进入了与任务类型不符的托管面板')
            if map_tracker(ctx, frame) != (map_progress, map_total, gear):
                raise RuntimeError('未能确认仍在原委托地图，停止重试')
            if not controller.post_click(*gear).wait().succeeded:
                raise RuntimeError('重新打开委托托管失败')
            self.wait(ctx, controller, heading)
        frame=_capture(controller)
        done,total=read_commission_progress(ctx,frame,'CommissionCollectProgress' if collect else 'CommissionHostProgress')
        cost,available=read_ratio(ctx,frame,'CommissionCollectCost' if collect else 'CommissionHostCost')
        detail=ctx.run_recognition('CommissionCollectAmount' if collect else 'CommissionHostAmount',frame)
        values=[str(getattr(a,'text','')).strip() for a in all_results(detail)]
        if collect:
            expected=ctx.run_recognition('CommissionCollectExpected',frame)
            expected_values=[str(getattr(a,'text','')).strip() for a in all_results(expected)]
            valid_amount=values and values[0].isdigit() and 1<=int(values[0])<=20 and expected_values==[str(total-done)]
        else:valid_amount=values==[str(total-done)]
        if 0 <= available < cost and cost > 0:
            raise RuntimeError(f'体力不足：托管需要{cost}点，当前只有{available}点；请将委托排在耗尽体力的任务之前')
        if not (0<=done<total==map_total and valid_stamina_cost(cost, available) and valid_amount):
            raise RuntimeError(f'托管进度、数量或体力不明确：{done}/{total}，{cost}/{available}，{values}')
        start=self.wait(ctx,controller,'CommissionCollectStart' if collect else 'CommissionHostStart')
        bx,by,bw,bh=rect(start.box)
        if not controller.post_click(bx+bw//2,by+bh//2).wait().succeeded:raise RuntimeError('托管启动失败')
        print(f'[委托] {kind} {title}：托管{values[0]}次，预计体力{cost}/{available}',flush=True)
        gear=wait_for_hosting(ctx,controller,total,int(values[0]),collect)
        # Completion counter can update before hosting ends; inspect the gear
        # and require the original Start button, not the End hosting button.
        time.sleep(2)
        if not controller.post_click(*gear).wait().succeeded:raise RuntimeError('托管结束复核失败')
        self.wait(ctx,controller,'CommissionCollectStart' if collect else 'CommissionHostStart',10)
        if not controller.post_click(360,1120).wait().succeeded:raise RuntimeError('关闭托管面板失败')
        time.sleep(.5)
        if locate(ctx,'CommissionCollectHostTitle' if collect else 'CommissionHostTitle',_capture(controller)):
            raise RuntimeError('托管面板未关闭，停止返回')
        print('[委托] 已确认地图目标完成，返回列表复核',flush=True)
        if not controller.post_click(72,1220).wait().succeeded:raise RuntimeError('退出委托地图失败')
        time.sleep(3)
        detail=ctx.run_task('NavigationRecovery')
        if not detail or not detail.status.succeeded:raise RuntimeError('返回主界面失败')
        detail=ctx.run_task('CommissionReturnMenu')
        if not detail or not detail.status.succeeded:raise RuntimeError('返回委托页面失败')
