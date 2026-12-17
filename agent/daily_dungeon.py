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
        require(type(self.target) is int and 1 <= self.target <= 4 and type(self.like) is bool
                and self.level in ('普通', '困难', '噩梦', '炼狱')
                and re.fullmatch('[一-鿿]{2,10}', self.name), '副本参数无效')
        print(f'[日常副本] {self.name}·{self.level}，目标 {self.target} 次，最低评级 {self.minimum}，点赞 {self.like}', flush=True)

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

    def select(self, f):
        for direction in (1, -1):
            previous = None
            for _ in range(9):
                cards = self.read(f, 'Maps')
                if self.name in cards:
                    self.tap(*cards[self.name])
                    detail = self.wait('Match', '匹配')
                    tabs = self.read(detail, 'Tabs')
                    require(self.level in tabs, '指定难度没有开放或无法识别')
                    if self.level+'副本奖励' not in self.read(detail, 'Reward'):
                        self.tap(*tabs[self.level])
                    self.detail()
                    return
                signature = sorted((k, y//36) for k, (_, y) in cards.items()
                                   if len(k) >= 3 and '倒计时' not in k)
                if signature == previous:
                    break
                previous = signature
                require('馈赠' in self.read(f, 'Back'), '已离开地图列表')
                require(self.ctrl.post_swipe(350, 640-direction*285, 350, 640+direction*285,
                                             480).wait().succeeded, '翻页失败')
                time.sleep(1)
                f = self.frame()
        raise ValueError('未找到 '+self.name)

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
        while time.monotonic() < deadline:
            f = self.frame()
            if accepted and '领取奖励' in self.read(f, 'Claim') and '掉落奖励' in self.read(f, 'Summary'):
                return f
            buttons = self.read(f, 'Accept')
            match = self.read(f, 'Match')
            accept = buttons.get('接受') or match.get('接受')
            if accept:
                team = self.read(f, 'Team')
                title = re.sub('[^一-鿿]', '', ''.join(sorted(team,key=team.get)))
                if self.name+self.level not in title:
                    time.sleep(.2)
                    continue
                self.tap(*accept)
                # A teammate timeout can return us to the queue without a new match tap.
                if not accepted:
                    deadline = time.monotonic()+560
                accepted = True
                print('[日常副本] 已接受匹配，等待队伍就绪及结算', flush=True)
                continue
            if '匹配' in match and '日常副本' in self.read(f, 'Header'):
                raise ValueError('排队已结束，未进入战斗')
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
        left = quota(self.read(self.open_list(), 'Header'))
        if left == 0 and self.target <= 2:
            return False
        self.select(self.frame())
        done, left = self.prepare(left)
        if done >= self.target:
            return False
        if not self.settle(self.battle(left), left):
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
