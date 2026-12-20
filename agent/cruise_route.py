"""Follow the game's locator in deep space, independently of world exploration."""
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
import time

import cv2
import numpy as np

from world_explorer import _parse_coords, _read_stamina_tight, _tap

ROOT = Path(__file__).resolve().parents[1]
ZONES = ('深空锚地', '碎星环带')


@dataclass(frozen=True)
class AtCockpit:
    claimed: int


def needs_transfer(rows, coords):
    if not coords:
        return False
    for t,(x,y,_,_) in rows:
        if x < 310 and 900 < y < 1045:
            goal = re.search(r'探索((?:深空锚地|碎星环带)[一二三四五六七八九十]+)', t)
            if goal and goal[1] != coords[0]:
                return True
    return False


def east_fog(rows):
    # Sector IV, first island: the hidden statue is east of the progress label.
    if not any(t == '星域四' for t,_ in rows):
        return None
    for t,(x,y,_,_) in rows:
        if '碎星环带' in t and any(
                '探索度' in label and '91%' in label and abs(px-x)<50 and 35<py-y<75
                for label,(px,py,_,_) in rows):
            if x+278 < 640 and 205 < y < 1150:
                return x+278, y-110


def is_zone(rows, from_cockpit=False):
    coords = _parse_coords(rows)
    if from_cockpit and coords and any(
            x < 310 and 890 <= y <= 1045 and ('/100' in t or '后区域解锁' in t)
            for t,(x,y,_,_) in rows):
        return True
    # A right-edge locator can obscure the numbers below the minimap.
    return bool(coords and coords[0].startswith(ZONES)) or any(
        x >= 450 and 240 <= y <= 310 and t.startswith(ZONES)
        for t, (x,y,_,_) in rows)


@lru_cache(None)
def template(name):
    path = ROOT / 'resource/base/image/button' / ('cruise_' + name + '.png')
    return cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)


def locate(frame, name='locator'):
    x, y, w, h = {
        'off': (220, 965, 110, 90),
        'camp': (50, 190, 545, 700),
        'crystal': (280, 560, 160, 160),
    }.get(name, (0, 0, 720, 1280))
    needle = template(name)
    scores = cv2.matchTemplate(frame[y:y+h, x:x+w], needle, cv2.TM_CCOEFF_NORMED)
    _, score, _, (u, v) = cv2.minMaxLoc(scores)
    if score >= .85:
        return x + u + needle.shape[1]//2, y + v + needle.shape[0]//2


def quest_card(rows, from_cockpit=False):
    # The card shifts upwards when the reward expands, also on the home screen.
    card = [(t, y) for t, (x, y, w, h) in rows if x < 310 and 890 <= y <= 1045]
    if is_zone(rows, from_cockpit) or any(any(zone in t for zone in ZONES) for t, _ in card):
        for t, y in card:
            m = re.search(r'(\d{1,3})\s*[/／]\s*100(?!\d)', t)
            if m and int(m[1]) <= 100:
                return int(m[1]), (280, y+22)
    return None, None


def target(marker, camp=False):
    x, y = marker
    if min(x, 720-x, y, 1280-y) <= 64:
        return '定位镜头', marker
    if y > 880 or (x > 510 and y < 295):
        return None
    return ('清剿营地', (x, y+140)) if camp else ('前往目标', (x, y+80))


def free_statue(rows):
    text = ''.join(t for t, _ in rows).replace(' ', '')
    if ('失落女神像' in text and '激活条件' in text and '激活奖励' in text
            and re.search(r'探索度达到100%[（(]100%[）)]', text)
            and not re.search('消耗|花费|购买|晨星|支付', text)):
        return next(((x+w//2,y+h//2) for t,(x,y,w,h) in rows
                     if t == '解锁' and 950 < y < 1070 and 250 < x < 440), None)


def follow_route(sess, minutes, reserve, claim, losses, limit):
    deadline = time.monotonic() + minutes * 60
    history = deque(maxlen=20)
    last_coords = best = pending = None
    claimed = misses = retries = resets = defeats = 0
    still = 0
    overview = False
    seek_gate = False
    resource_step = None
    pickups = 0
    fog_checked = pad_tapped = False
    map_scan = False
    scanned_at = None
    statue_attempted = False
    portal_selected = returning = False
    locked = None
    last_gain = time.monotonic()
    visited_zones = set()
    frame = None
    invite_since = None
    camera_reading = None

    def stop(reason, success=False):
        print(f'[星域] {reason}，已领取 {claimed}，最近进度 {best}', flush=True)
        if not success and frame is not None:
            path = ROOT / 'debug' / ('cruise-' + time.strftime('%Y%m%d-%H%M%S'))
            path.parent.mkdir(exist_ok=True)
            path.with_suffix('.png').write_bytes(cv2.imencode('.png', frame)[1].tobytes())
            path.with_suffix('.txt').write_text('\n'.join(history) + '\n' + reason, encoding='utf8')
        return success

    def tap(label, point, delay=1.2):
        line = f'{coords} 进度 {progress} {label} {point}'
        print('[星域] ' + line, flush=True)
        history.append(line)
        _tap(sess, *point, jitter=0)
        time.sleep(delay)

    while time.monotonic() < deadline:
        frame = sess.post_screencap().wait().get()
        rows = sess.ocr(frame)
        text = ' '.join(t for t, (_, y, _, _) in rows if y < 1050 or y > 1170)
        coords = _parse_coords(rows)
        progress, reward = quest_card(rows, True)
        history.append(f'{coords} {progress} {text[:140]}')
        if re.search('购买|充值|支付|兑换|是否消耗|花费|消耗.*(?:晨星|钻石|体力)', text):
            return stop('出现消费提示')
        if '组队邀请' in text:
            invite_since = invite_since or time.monotonic()
            if time.monotonic()-invite_since > 35:
                return stop('组队邀请持续遮挡操作区域')
            time.sleep(1)
            continue
        invite_since = None
        if '失落女神像' in text:
            unlock = free_statue(rows)
            if not unlock or not claim or statue_attempted:
                return stop('未确认神像免费解锁条件')
            statue_attempted = True
            tap('激活已达成的神像', unlock, 5)
            continue
        if portal_selected and '失落传送阵' in text and '古老的传送法阵' in text:
            go = next(((x+w//2,y+h//2) for t,(x,y,w,h) in rows
                       if t == '传送' and 815 < y < 935 and 250 < x < 440), None)
            if not go or returning:
                return stop('无法确认传送状态')
            returning = True
            tap('使用失落传送阵', go, 4)
            continue
        if returning and '星海巡游' in text and '馈赠' in text:
            return stop('已返回巡游驾驶舱，继续航行', AtCockpit(claimed))
        if '获得奖励' in text or '点击空白' in text:
            tap('关闭奖励', (360, 876))
            continue
        if '神力使你的潜力' in text:
            time.sleep(1)
            continue
        if resource_step in ('back','fog','statue','poi') and '失落神像' in text and '传送门' in text:
            tap('查看总览选中的位置', (72,1218))
            resource_step = {'back':'collect','fog':'walk','statue':None,'poi':'interact'}[resource_step]
            continue
        if map_scan:
            if '传送门' in text and '失落神像' in text and '星域' in text:
                map_scan = False
                poi = locate(frame,'enemy') or locate(frame,'green')
                if poi and 140 < poi[1] < 1160 and 50 < poi[0] < 630:
                    tap('选择沿途营地或资源',poi)
                    resource_step = 'poi'
                else:
                    tap('返回星域继续定位',(72,1218))
                continue
            misses += 1
            if misses >= 5:
                return stop('未能确认沿途目标')
            time.sleep(1)
            continue
        if seek_gate:
            if '传送门' in text and '失落神像' in text and '星域' in text:
                statue_pin = locate(frame,'mapstatue')
                if claim and not statue_attempted and statue_pin:
                    seek_gate = False
                    resource_step = 'statue'
                    tap('定位总览神像',statue_pin)
                    continue
                green = locate(frame,'green')
                if green and 20 < green[1] < 1200 and 20 < green[0] < 650:
                    if pickups >= 3:
                        return stop('旧星域仍有未清理资源')
                    seek_gate = False
                    resource_step = 'back'
                    tap('定位旧星域剩余绿点', green)
                    continue
                fog = east_fog(rows)
                if fog and not fog_checked:
                    seek_gate = False
                    fog_checked = True
                    resource_step = 'fog'
                    tap('定位碎星环带一东侧迷雾',fog)
                    continue
                gate = locate(frame, 'gate')
                if not gate or gate[1] > 1130 or (gate[0] > 535 and gate[1] < 150):
                    return stop('星域总览未找到已开启的金色传送阵')
                tap('选择总览金色传送阵', gate)
                portal_selected = True
                seek_gate = False
                continue
            misses += 1
            if misses >= 5:
                return stop('无法确认星域总览')
            time.sleep(1)
            continue
        if overview:
            if '传送门' in text and '失落神像' in text:
                tap('回到角色位置', (72,1218))
                overview = False
            else:
                misses += 1
                if misses >= 5:
                    return stop('未识别到星域总览')
                time.sleep(1)
            continue
        if '战斗失败' in text or '挑战失败' in text:
            defeats += 1
            back = next(((x+w//2,y+h//2) for t,(x,y,w,h) in rows
                         if t in ('返回','退出战斗') and y >= 600), None)
            if defeats >= losses or not back:
                return stop('战败，停止探索')
            tap('战败返回', back, 2)
            continue
        if '战斗胜利' in text:
            defeats = 0
        if '加载中' in text or '战斗中' in text:
            time.sleep(1)
            continue
        if pending and ('星海巡游' in text and '馈赠' in text or '家园' in text and not coords):
            claimed += 1
            return stop('领取后已退出星域', True)
        timer = next((t for t,(x,y,_,_) in rows if x < 300 and 900 <= y <= 1045
                      and re.search(r'\d+[:：]\d+.*后区域解锁', t)), None)
        if not is_zone(rows, True) or (progress is None and not timer) or re.search('取消|是否|确认前往', text):
            misses += 1
            if misses >= 6:
                return stop('无法确认星域任务或弹窗')
            time.sleep(1)
            continue
        if pending:
            if progress == 100:
                misses += 1
                if misses >= 5:
                    return stop('未确认领奖结果')
                time.sleep(1)
                continue
            claimed += 1
            pending = None
            if not timer:
                best = None
            if claimed >= limit:
                return stop('达到推进上限', True)
        if timer:
            locked = timer
            if not claim or statue_attempted or not (locate(frame,'guide') or locate(frame,'statue')):
                return stop('等待区域开放：' + timer, True)
        elif best is None or progress > best:
            best = progress
            last_gain = time.monotonic()
            retries = resets = 0
        if progress == 100:
            if not claim:
                return stop('探索完成，已关闭领奖', True)
            tap('领取探索任务', reward, 2)
            pending = True
            misses = 0
            continue
        if coords and coords[0].startswith(ZONES) and coords[0] not in visited_zones:
            visited_zones.add(coords[0])
            print(f'[星域] 到达 {coords[0]}，任务进度 {progress}/100',flush=True)
            last_gain = time.monotonic()
            resets = 0
        if time.monotonic() - last_gain > 90:
            return stop('90 秒未增加探索度')
        if coords != last_coords:
            last_coords = coords
            still = retries = 0
        # Wait for coordinates to settle. Camera snaps must not trigger a return to the avatar.
        if still < 1:
            still += 1
            time.sleep(.85)
            continue
        stamina = _read_stamina_tight(sess, frame)
        marker = locate(frame)
        # Moving the camera can put the avatar pointer over the stamina HUD.
        # Reuse the reading only for the immediately following target tap.
        if (stamina is None and camera_reading and marker and coords
                and camera_reading[0] == coords and time.monotonic()-camera_reading[1] < 8
                and abs(marker[0]-360)<30 and abs(marker[1]-640)<30):
            stamina = camera_reading[2]
        camera_reading = None
        if stamina is None:
            return stop('无法确认体力')
        if stamina <= reserve:
            if locked:
                return stop('保留体力，等待区域开放：' + locked, True)
            return stop('达到体力保留值，探索未完成')
        if resource_step == 'interact':
            tap('处理沿途目标',(360,640),2.5)
            resource_step = None
            still = 0
            continue
        if resource_step == 'walk':
            tap('探开神像附近迷雾',(340,630),3)
            resource_step = None
            still = 0
            continue
        if resource_step == 'collect':
            crystal = locate(frame,'crystal')
            if not crystal:
                return stop('未确认绿点对应的资源')
            tap('收集旧星域剩余资源',crystal,3)
            resource_step = None
            pickups += 1
            still = 0
            continue
        switch = locate(frame, 'off')
        if marker and switch and needs_transfer(rows,coords) and scanned_at != coords:
            scanned_at = coords
            map_scan = True
            tap('检查跨区路上的营地和资源',(616,176))
            continue
        if (not marker and not switch and not locked and not portal_selected
                and needs_transfer(rows,coords) and locate(frame,'pad')):
            portal_selected = returning = True
        if switch:
            x, y = switch
            enabled = frame[y-11:y+12, x-11:x+12].max() > 135
        camp = locate(frame, 'camp')
        if retries >= 3:
            if resets:
                return stop('重新定位后仍无进展')
            tap('查看角色附近的阻挡', (616,176))
            overview = True
            resets += 1
            retries = 0
            continue
        if returning and not pad_tapped and (pad := locate(frame,'pad')) and 500 < pad[1] < 800:
            pad_tapped = True
            returning = False
            tap('启动脚下传送阵',(pad[0]+100,pad[1]-16),2)
        elif not marker and not switch and claim and not statue_attempted and (guide := locate(frame,'guide')):
            tap('定位失落神像', guide)
        elif not marker and not switch and claim and not statue_attempted and (statue := locate(frame,'statue')):
            tap('前往失落神像', statue, 3)
        elif (not marker and not switch and not locked and not portal_selected
              and needs_transfer(rows,coords)):
            portal = locate(frame,'portal')
            if portal and 160 < portal[1] < 850:
                portal_selected = True
                tap('前往已开启的传送阵', (min(690,portal[0]+32),portal[1]+86), 4)
            else:
                seek_gate = True
                tap('在星域总览查找传送阵', (616,176))
        elif camp and marker:
            tap('清剿拦路营地', (camp[0],camp[1]+64), 2.5)
        elif not marker and switch and not enabled:
            tap('开启任务定位', switch)
            still = 0
            misses += 1
            if misses >= 3:
                return stop('无法开启任务定位')
            continue
        elif marker and 885 <= marker[1] < 1216 and 64 < marker[0] < 656 and coords:
            print('[星域] 将聊天栏附近的目标移到可操作区域',flush=True)
            sess.post_swipe(360,810,360,390,420).wait()
            time.sleep(1)
        elif (marker and (action := target(marker, '剿灭营地' in text))
              and (coords or action[0] == '定位镜头')):
            if action[0] == '定位镜头':
                camera_reading = coords,time.monotonic(),stamina
            tap(*action, delay=1.8)
        else:
            misses += 1
            if misses >= 5:
                return stop('未找到可操作的黄色目标')
            time.sleep(1)
            continue
        misses = 0
        retries += 1
        still = 0
    return stop('达到时间上限，探索未完成')
