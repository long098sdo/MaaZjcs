"""One verified dungeon reward per pipeline invocation, with game-side daily limits."""
import json
import re
import time

import cv2
import numpy as np
from maa.custom_action import CustomAction
from collab_activity import ContextController, _capture
from navigation_guard import NavigationGuard, locate


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


LEVELS = ('普通', '困难', '噩梦', '炼狱')
MAP_NAME = re.compile(r'[一-鿿]{2,12}')


def map_cards(items):
    """Card titles are centered and much taller than descriptions and timers."""
    lines, locked = {}, []
    for item in items:
        x,y,w,h = item.box
        title = re.sub(r'\s+', '', item.text)
        if '倒计时' in title or '解锁条件' in title:
            locked.append(y+h//2)
        elif (item.score >= .76 and re.fullmatch('[一-鿿]+',title)
              and 42 <= h <= 82 and 165 <= y+h//2 <= 1100):
            center = y+h//2
            line = next((row for row in lines if abs(row-center)<20), center)
            lines.setdefault(line,[]).append((x,x+w,title))
    names = []
    for y, parts in lines.items():
        parts.sort()
        name = ''.join(part[2] for part in parts)
        if (MAP_NAME.fullmatch(name) and abs(parts[0][0]+parts[-1][1]-720)<=92
                and parts[-1][1]-parts[0][0]>=max(100,48*min(8,len(name)))
                and all(abs(y-c)>115 for c in locked)):
            names.append((name,y))
    # The countdown marks the frontier. There may be several locked pages below it.
    return sorted(names,key=lambda pair:-pair[1]), min(locked,default=None)


def card_locked(frame, y):
    # The unreleased cards have a grey padlock instead of the rating badge.
    roi = frame[y-125:y-55,630:684,:3]
    mask = np.uint8((roi.min(axis=2)>110) & (np.ptp(roi,axis=2)<30))
    for c in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        _,_,w,h = cv2.boundingRect(c)
        if 26 <= w <= 36 and 29 <= h <= 41 and cv2.contourArea(c)>450:
            return True
    return False


def tab_locked(frame, point):
    # The small padlock sits above/right of a grey tab label. Ignore yellow selected tabs.
    x,y = point
    roi = frame[y-30:y-3,x+25:x+44,:3]
    require(roi.shape[:2] == (27,19), '难度按钮位置异常')
    return np.mean((roi.min(axis=2)>110) & (np.ptp(roi,axis=2)<32)) > .22


def quota(rows):
    values = [int(m[1]) for s in rows
              if (m := re.fullmatch(r'每日领奖次数[:：]([012])/2', s))]
    require(len(values) == 1, '剩余次数不明确')
    return values[0]


def offer(rows):
    require(any(re.fullmatch(r'是否使用晨星购买日?常副本领奖次数[?？]?', s) for s in rows),
            '未确认晨星副本购买提示')
    limits = [int(m[1]) for s in rows if (m := re.fullmatch(r'今日限购[:：]([012])/2', s))]
    require(len(limits) == 1, '今日限购不明确')
    return limits[0]


def validate_order(rows, used, target):
    require(offer(rows) == used and 0 <= used < target - 2 <= 2, '超过每日目标')
    amounts = [s for s in rows if s.startswith('购买') and s != '购买']
    require(amounts in (['购买1/2次'], [f'购买1/{2-used}次']), '并非单次购买')
    prices = [int(m[1]) for s in rows if (m := re.fullmatch(r'(?:消费\D*)?(\d+)', s))]
    require(prices == [[100, 150][used]] and any(s.startswith('消费') for s in rows),
            '晨星报价与预期不符')
    require('购买' in rows and '取消' in rows, '未确认购买按钮')
    return prices[0]


def verify_claim(dialog, left):
    text = ''.join(k for k in sorted(dialog, key=lambda k: dialog[k][1]))
    require('消耗1次领奖次数' in text and '领取1次本次副本奖' in text
            and re.search(f'可领奖次数[:：]{left}(?![0-9])', text)
            and not any(s in text for s in ('晨星', '购买', '钻石')), '无法确认仅消耗1次领奖次数')


def likes(frame):
    # Only the white pill with a dark thumb below a human teammate is actionable.
    strip = frame[778:859, :720, :3]
    mask = cv2.inRange(strip, (186, 186, 186), (255, 255, 255))
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if not (61 <= w <= 99 and 26 <= h <= 47 and 1.7 < w/h < 3.1):
            continue
        cx, cy = x+w//2, y+h//2
        if min(abs(cx-slot) for slot in (119, 280, 440, 602)) > 32:
            continue
        middle = mask[cy-10:cy+10, cx-14:cx+14]
        if .72 < cv2.contourArea(c)/(w*h) and .18 < np.mean(middle == 0) < .91:
            yield cx, cy+778


class Session:
    def __init__(self, context, argv):
        self.ctx, self.argv = context, argv
        self.ctrl = ContextController(context)
        # MFA applies options separately and replaces custom_action_param.
        # Separate nodes preserve each value even when the host merges shallowly.
        opt = {}
        for key in ('map', 'difficulty', 'target', 'like', 'grade'):
            node = context.get_node_data('DungeonSetting' + key.title()) or {}
            data = node.get('attach') or {}
            require(key in data, f'未加载副本选项 {key}')
            opt[key] = data[key]
        legacy = json.loads(argv.custom_action_param or '{}') or {}
        if legacy:
            require(set(legacy) in (set(opt), set(opt)-{'grade'}), '旧版副本参数不完整，请重新加载任务')
            opt.update(legacy)
        self.minimum = opt['grade']
        require(self.minimum in ('S', 'A', 'B'), '最低领奖评级无效')
        self.name, self.level = opt['map'], opt['difficulty']
        self.target, self.like = opt['target'], opt['like']
        def setting(key, default):
            node = context.get_node_data('DungeonSetting'+key.title()) or {}
            return (node.get('attach') or {}).get(key,default)
        self.mode = 'fixed' if legacy else setting('mode','fixed')
        self.purchase = setting('purchase',False)
        require(self.mode in ('playable', 'fixed') and type(self.purchase) is bool,
                '选图或购买设置无效')
        require(type(self.target) is int and 1 <= self.target <= 4 and type(self.like) is bool
                and self.level in (*LEVELS, '自动') and MAP_NAME.fullmatch(self.name), '副本参数无效')
        print(f'[日常副本] {self.level}，目标 {self.target} 次，最低评级 {self.minimum}，点赞 {self.like}', flush=True)

    def frame(self):
        require(not self.ctx.tasker.stopping, '已停止')
        return _capture(self.ctrl)

    def read(self, frame, region):
        result = self.ctx.run_recognition('Dungeon'+region, frame)
        rows = {}
        for item in getattr(result, 'all_results', []) or []:
            if item.score >= .76:
                x, y, w, h = item.box
                rows[re.sub(r'\s+', '', item.text)] = (x+w//2, y+h//2)
        return rows

    def tap(self, x, y):
        require(not self.ctx.tasker.stopping and self.ctrl.post_click(x, y).wait().succeeded,
                '点击失败或已停止')
        time.sleep(.85)

    def wait(self, region, label, seconds=9):
        end = time.monotonic()+seconds
        while time.monotonic() < end:
            f = self.frame()
            if label in self.read(f, region):
                return f
            time.sleep(.4)
        raise ValueError('等待超时 '+label)

    def open_list(self):
        f = self.frame()
        if '馈赠' in self.read(f, 'Back') and '日常副本' in self.read(f, 'Header'):
            return f
        if '日常副本' not in self.read(f, 'Entry'):
            require(NavigationGuard().run(self.ctx, self.argv), '无法返回家园')
            note = locate(self.ctx, 'NotePage', self.frame())
            require(note, '未找到笔记')
            self.tap(note.box.x + note.box.w//2, note.box.y + note.box.h//2)
            self.wait('Entry', '日常副本')
        self.tap(154, 228)
        return self.wait('Back', '馈赠')

    def cards(self, f):
        require('馈赠' in self.read(f,'Back') and '日常副本' in self.read(f,'Header'),
                '已离开副本列表')
        result = self.ctx.run_recognition('DungeonMaps', f)
        return map_cards(getattr(result,'all_results',[]) or [])

    def scroll(self, newer):
        start,end = (895,360) if newer else (350,875)
        require(not self.ctx.tasker.stopping and
                self.ctrl.post_swipe(350,start,350,end,700).wait().succeeded,'副本翻页失败')
        time.sleep(1.4)
        return self.frame()

    def newest_page(self, f):
        previous = None
        for _ in range(20):
            cards, timer = self.cards(f)
            if timer is not None:
                return f
            if cards and previous and len(cards)==len(previous) and all(
                    a==b and abs(y-z)<32 for (a,y),(b,z) in zip(cards,previous)):
                return f
            previous = cards
            f = self.scroll(True)
        raise ValueError('无法确认副本列表底部')

    def verify_map(self, f, attempted=None):
        title = {re.sub('[^一-鿿]', '', s) for s in self.read(f, 'Title')}
        require(self.name in title or any(self.name+d in title for d in LEVELS),
                '详情标题与地图卡片不符')
        if attempted:
            # A low-confidence difficulty label may be absent. A conflicting one
            # can mean the previous tab is still visible after the tap.
            require(not any(d != attempted and (d in title or self.name+d in title)
                            for d in LEVELS), '未切换到目标难度')

    def try_level(self, f):
        self.verify_map(f)
        tabs = self.read(f,'Tabs')
        require('普通' in tabs, '难度栏识别不完整')
        levels = reversed(LEVELS) if self.level == '自动' else (self.level,)
        for level in levels:
            if level not in tabs or tab_locked(f, tabs[level]):
                continue
            if level+'副本奖励' not in self.read(f, 'Reward'):
                self.tap(*tabs[level])
                f = self.frame()
            # A tab may be clickable even when its entry conditions aren't met.
            if ('解锁条件' in self.read(f, 'Reward') and
                    '解锁条件未达成' in self.read(f, 'Locked')):
                self.verify_map(f, level)
                print(f'[日常副本] {self.name}·{level} 未解锁', flush=True)
                continue
            self.level = level
            self.detail()
            return True
        return False

    def select(self, f):
        auto = self.mode == 'playable'
        f = self.newest_page(f)
        seen = set()
        previous = None
        for _ in range(48):
            cards,timer = self.cards(f)
            candidates = [(n,y) for n,y in cards if n not in seen and (auto or n == self.name)
                          and (timer is None or y<timer) and not card_locked(f,y)]
            if not candidates:
                signature = tuple(n for n,_ in cards)
                if previous == signature:
                    break
                previous = signature
                f = self.scroll(False)
                continue
            name,y = candidates[0]
            seen.add(name)
            # Momentum after swiping can shift cards after the first capture.
            for _ in range(4):
                fresh = self.frame()
                current, frontier = self.cards(fresh)
                positions = [z for n,z in current if n==name and not card_locked(fresh,z)
                             and (frontier is None or z<frontier)]
                if len(positions)==1:
                    previous_y,y = y,positions[0]
                    if abs(previous_y-y)<22:
                        break
                time.sleep(.35)
            else:
                raise ValueError('未能稳定确认地图卡片：'+name)
            self.name = name
            print(f'[日常副本] 检查地图 {name}',flush=True)
            self.tap(360,y)
            detail = self.frame()
            if '馈赠' in self.read(detail,'Back'):
                raise ValueError('未进入副本详情：'+name)
            if self.try_level(detail):
                print(f'[日常副本] 已复核 {name}·{self.level}',flush=True)
                return
            print(f'[日常副本] {name} 未开放 {self.level}',flush=True)
            self.tap(71,1215)
            f = self.wait('Back','馈赠')
            require(auto, '指定副本的难度尚未开放')
        raise ValueError('没有可打副本：'+self.level if auto else '未找到已开放的指定副本：'+self.name)

    def detail(self):
        f = self.wait('Match', '匹配')
        require(any(re.sub('[^一-鿿]', '', s) in (self.name, self.name+self.level)
                    for s in self.read(f, 'Title'))
                and self.level+'副本奖励' in self.read(f, 'Reward'), '副本或难度不匹配')
        return f

    def prepare(self, left):
        f = self.detail()
        q = self.read(f, 'Quota')
        if '今日领奖次数已耗尽' in q:
            require(left == 0, '耗尽提示与列表不符')
            return 4, 0
        require(quota(q) == left, '详情与列表次数不符')
        if not self.purchase:
            return 2-left,left
        if self.target <= 2 and not left:
            return 2, 0
        # OCR sometimes drops the tiny plus. Only use the fallback inside its yellow circle.
        button = q.get('+', (492, 1034))
        x, y = button
        require(465 <= x <= 512 and 1012 <= y <= 1056 and
                np.mean(cv2.inRange(f[y-10:y+10, x-10:x+10, :3],
                                    (0, 148, 146), (165, 255, 255)) > 0) > .18,
                '无法核实今日限购入口')
        self.tap(x, y)
        dialog = self.wait('Offer', '取消')
        try:
            rows = self.read(dialog, 'Offer')
            used = offer(rows)
            done = 2 + used - left
            print(f'[日常副本] 已领奖 {done}/{self.target}，已购 {used}，剩余 {left}', flush=True)
            if done >= self.target or left:
                self.tap(*rows['取消'])
                return done, left
            price = validate_order(rows, used, self.target)
            fresh = self.read(self.frame(), 'Offer')
            require(validate_order(fresh, used, self.target) == price and
                    fresh['购买'][1] > 705 and fresh['购买'][0] > 390, '购买按钮或报价变化')
        except ValueError:
            if '取消' in rows:
                self.tap(*rows['取消'])
            raise
        self.tap(*fresh['购买'])
        require(quota(self.read(self.detail(), 'Quota')) == 1, '购买后次数未增加，停止重复购买')
        print(f'[日常副本] 已花费 {price} 晨星购买 1 次', flush=True)
        return done, 1

    def battle(self, left):
        f = self.detail()
        require(quota(self.read(f, 'Quota')) == left > 0, '匹配前领奖次数变化')
        self.tap(*self.read(f, 'Match')['匹配'])
        deadline = time.monotonic()+600
        accepted = False
        idle_since = None
        last_accept = None
        while time.monotonic() < deadline:
            f = self.frame()
            if accepted and '领取奖励' in self.read(f, 'Claim') and '掉落奖励' in self.read(f, 'Summary'):
                return f
            buttons = self.read(f, 'Accept')
            match = self.read(f, 'Match')
            if '取消匹配' in match:
                last_accept = None
            accept = buttons.get('接受') or match.get('接受')
            if accept:
                idle_since = None
                team = self.read(f, 'Team')
                title = re.sub('[^一-鿿]', '', ''.join(sorted(team,key=team.get)))
                if (self.name+self.level not in title or
                        (last_accept is not None and time.monotonic()-last_accept<3)):
                    time.sleep(.2)
                    continue
                self.tap(*accept)
                last_accept = time.monotonic()
                # A teammate timeout can return us to the queue without a new match tap.
                if not accepted:
                    deadline = time.monotonic()+560
                accepted = True
                print('[日常副本] 已接受匹配，等待队伍就绪及结算', flush=True)
                continue
            # The transparent team animation exposes the underlying Match button.
            # Only a sustained return to this exact detail screen is a queue exit.
            if ('匹配' in match and '取消匹配' not in match
                    and '日常副本' in self.read(f, 'Header')
                    and not any('进入' in s for s in self.read(f,'Team'))
                    and self.level+'副本奖励' in self.read(f,'Reward')
                    and any(re.sub('[^一-鿿]', '', s) in (self.name,self.name+self.level)
                            for s in self.read(f,'Title'))):
                now = time.monotonic()
                if idle_since is None:
                    idle_since = now
                if now-idle_since >= 4 and (last_accept is None or now-last_accept >= 25):
                    raise ValueError('已稳定返回副本详情页，未进入战斗')
            else:
                idle_since = None
            time.sleep(1 if accepted else .35)
        cancel = self.read(self.frame(), 'Match').get('取消匹配')
        if cancel:
            self.tap(*cancel)
        raise ValueError('等待结算超时' if accepted else '匹配超时')

    def grade(self):
        previous = None
        for _ in range(14):
            f = self.frame()
            require('领取奖励' in self.read(f, 'Claim') and '掉落奖励' in self.read(f, 'Summary'),
                    '评级复核时已离开结算页')
            rows = set(self.read(f, 'Grade')) | set(self.read(f, 'GradeWide'))
            grade = next(iter(rows)) if len(rows) == 1 else None
            if grade in ('S', 'A', 'B', 'C', 'D') and grade == previous:
                return grade
            previous = grade
            time.sleep(.35)
        return None

    def skip_reward(self, left):
        self.tap(71, 1215)
        for _ in range(5):
            f = self.frame()
            if '馈赠' in self.read(f, 'Back'):
                break
            dialog = self.read(f, 'Confirm')
            text = ''.join(sorted(dialog, key=dialog.get))
            exit_prompt = re.search(r'尚未领取日常副本奖励[，,]是否要退出副本', text)
            if '确定' in dialog and '取消' in dialog and (exit_prompt or ('放弃' in text and '奖励' in text)):
                require(not any(s in text for s in ('消耗','购买','晨星','钻石')), '放弃提示涉及消耗')
                self.tap(*dialog['确定'])
                break
            time.sleep(.4)
        result = self.wait('Back', '馈赠')
        require(quota(self.read(result, 'Header')) == left, '跳过领奖后剩余次数发生变化')

    def settle(self, f, left):
        if self.like:
            count = 0
            candidates = list(likes(f))
            # The claim button can appear before the teammate buttons finish fading in.
            for _ in range(3):
                if len(candidates) >= 3:
                    break
                time.sleep(.45)
                f = self.frame()
                require('领取奖励' in self.read(f, 'Claim'), '结算页变化')
                candidates = list(likes(f))
            for x, y in candidates:
                current = self.frame()
                if ('领取奖励' in self.read(current, 'Claim')
                        and any(abs(a-x)<8 for a, _ in likes(current))):
                    self.tap(x, y)
                    count += 1
            print(f'[日常副本] 点击队友点赞 {count} 次', flush=True)
        grade = self.grade()
        if grade is None:
            self.skip_reward(left)
            raise ValueError('无法稳定识别结算评级，已退出并确认保留领奖次数')
        print(f'[日常副本] 本局评级 {grade}，最低领奖评级 {self.minimum}', flush=True)
        if 'DCBAS'.index(grade) < 'DCBAS'.index(self.minimum):
            self.skip_reward(left)
            print('[日常副本] 未达标，已保留领奖次数', flush=True)
            return False
        claim = self.read(self.frame(), 'Claim')
        require('领取奖励' in claim, '结算页变化')
        self.tap(*claim['领取奖励'])
        dialog = self.read(self.wait('Confirm', '确定'), 'Confirm')
        verify_claim(dialog, left)
        self.tap(*dialog['确定'])
        self.wait('Claim', '已领取', 15)
        self.tap(71, 1215)
        result = self.wait('Back', '馈赠')
        require(quota(self.read(result, 'Header')) == left-1, '领奖后未核实次数减少')
        return True

    def run(self):
        if not self.purchase and self.target > 2:
            print('[日常副本] 晨星购买关闭，本次最多领取 2 次',flush=True)
            self.target = 2
        left = quota(self.read(self.open_list(), 'Header'))
        if left == 0 and self.target <= 2:
            return False
        self.select(self.frame())
        done, left = self.prepare(left)
        if done >= self.target:
            return False
        claimed = self.settle(self.battle(left), left)
        if not claimed:
            return True
        print(f'[日常副本] 已完成 {done+1}/{self.target}', flush=True)
        return done+1 < self.target


class DailyDungeon(CustomAction):
    def run(self, context, argv):
        try:
            more = Session(context, argv).run()
            # Each match gets a separate agent call and its own timeout.
            if not context.override_next(argv.node_name, [argv.node_name] if more else []):
                return False
            return more or NavigationGuard().run(context, argv)
        except Exception as exc:
            print(f'[日常副本] 停止：{exc}', flush=True)
            return False
