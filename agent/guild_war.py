"""Guild war on the Chinese server. Use only verified personal attack records."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from maa.custom_action import CustomAction
from collab_activity import ContextController, _capture
from draw_quota_journal import QuotaJournal

CN = timezone(timedelta(hours=8))
STATE = Path(__file__).resolve().parents[1] / 'config' / 'guild_war'


def available(now):
    local = now.astimezone(CN)
    return local.weekday() in (0, 2, 4) and 10 <= local.hour < 22


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def log(*args):
    print('[公会战]', *args, flush=True)


@dataclass(frozen=True)
class Row:
    name: str
    power: float
    hp: int
    y: int


def rank(rows, own, used, strategy, weak, wounded):
    def key(r):
        return (r.hp if strategy == 'finish' else 0,
                (weak or strategy == 'reward') and r.power >= own, r.hp if wounded else 0,
                r.power if weak else 0)
    return sorted((r for r in rows if r.hp and r.name not in used and not r.name.endswith('守卫')
                   and (strategy != 'safe' or r.power < own)), key=key)


def power(text):
    m = re.fullmatch(r'[^0-9]*([1-9]\d*(?:\.\d+)?)万', text)
    return float(m[1]) if m else 0


class Screen:
    def __init__(self, frame, items):
        self.frame = frame
        self.items = items
        self.text = '\n'.join(t for x, y, t in items)

    def area(self, x1, y1, x2, y2):
        return [t for x, y, t in self.items if x1 <= x <= x2 and y1 <= y <= y2]

    def one(self, *box):
        hits = self.area(*box)
        return hits[0] if len(hits) == 1 else ''

    def gate(self):
        return '公会活动' in self.area(0, 0, 230, 90) and '会讨伐' in self.text

    def field(self):
        return '公会战进行中' in self.area(490, 0, 720, 90) and '公会战' in self.area(0, 0, 230, 90)

    def badge(self):
        digits = self.area(455, 939, 512, 998) + self.area(298, 1168, 345, 1210)
        check(all(t in ('1','2','3') for t in digits) and len(set(digits)) <= 1, '角标不一致')
        return int(digits[0]) if digits else None

    def history(self):
        check('我的记录' in self.text and self.frame[980,380,:3].mean() < 90 and
              self.frame[350,122,:3].mean() > 160, '未确认个人进攻页')
        hits = {}
        for t in self.area(180, 404, 468, 942):
            if t.startswith('我方公会增加') or t.endswith('进攻分数'):
                continue
            m = re.fullmatch('(.+?)进攻(.+)', t)
            if m:
                check(m[2] not in hits, '同名记录')
                hits[m[2]] = m[1]
        check(bool(hits) != ('暂无记录' in self.text), '记录不明确')
        return hits

    def rows(self, own=False):
        cx = 170 if own else 556
        for x, y, name in self.items:
            if abs(x-cx) > 32 or not 238 <= y <= 1100 or power(name):
                continue
            value = power(self.one(cx-36, y+15, cx+36, y+38))
            if not value:
                continue
            left, right = (110,250) if own else (488,638)
            bar = self.frame[y-29:y-10, left:right, :3]
            b, g, r = bar.astype(np.int16).transpose(2,0,1)
            if own:
                if ((g > 160) & (r > 160) & (b < 130)).mean(axis=1).max() > .45:
                    yield Row(name, value, 100, y)
                continue
            hp = round(100 * ((r > 185) & (g < 145) & (r-g > 80)).mean(axis=1).max())
            if re.search('击破|挑战|不可|进攻中', ''.join(self.area(465,y-100,655,y-30))):
                hp = 0
            yield Row(name, value, hp, y)

    def verify(self, target, remaining):
        check('进攻对手' in self.text and '对手信息' in self.text and
              '前往挑战' in self.area(285,1030,435,1090) and
              self.one(315,590,405,625) == target.name and
              power(self.one(315,630,405,668)) == target.power and
              re.fullmatch(r'(?:[1-9]\d?|100)%', self.one(315,675,405,710)) and
              re.fullmatch(f'剩余挑战次数[：:]{remaining}', self.one(260,985,460,1028)) and
              not re.search('购买|消耗|支付|晨星|已挑战|已击破|不可挑战', self.text),
              '目标详情或次数不符')


def reconcile(path, hits):
    if path.exists():
        old = json.loads(path.read_text(encoding='utf8'))
        check(set(old['confirmed']) <= set(hits) and
              (not old['pending'] or old['pending'] in hits), '此前进攻尚未核实，禁止重试')


def save(path, hits, pending=None):
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', encoding='utf8') as fp:
        json.dump(dict(confirmed=list(hits), pending=pending), fp, ensure_ascii=False)
        fp.flush()
        os.fsync(fp.fileno())
    tmp.replace(path)


class Session:
    def __init__(self, ctx):
        self.ctx = ctx
        self.ctrl = ContextController(ctx)
        for key in ('mode','strategy','limit','weak','wounded'):
            setattr(self, key, ctx.get_node_data('GuildWar'+key.title())['attach'][key])
        self.frame = lambda: _capture(self.ctrl)
        self.now = lambda: datetime.now(CN)

    def read(self):
        check(not self.ctx.tasker.stopping, '任务停止')
        frame = self.frame()
        check(frame.shape[:2] == (1280,720), '分辨率不符')
        data = self.ctx.run_recognition('GuildWarScreen', frame)
        items = []
        for i in data.all_results if data else []:
            x,y,w,h = i.box
            if i.score > .62:
                items.append((x+w//2,y+h//2,re.sub(r'\s+', '', i.text)))
        return Screen(frame, items)

    def tap(self, x, y):
        check(not self.ctx.tasker.stopping and self.ctrl.post_click(x,y).wait().succeeded, '点击失败')
        time.sleep(1.3)

    def history(self):
        check(self.read().field(), '战场未确认')
        self.tap(46,250)
        s = self.read()
        check('对战记录' in s.text and '我的记录' in s.text and '进攻记录' in s.text, '记录入口异常')
        self.tap(485,987)
        hits = self.read().history()
        self.tap(355,1210)
        check(self.read().field(), '未返回战场')
        return hits

    def pages(self, down):
        # Leave overlapping rows even with inertial scrolling.
        a,b = (885,455) if down else (455,885)
        previous = {}
        for _ in range(36):
            s = self.read()
            check(s.field(), '战场已变更')
            rows = list(s.rows())
            yield s, rows
            current = {r.name:r.y for r in rows}
            if current and current.keys() == previous.keys() and all(abs(y-previous[n]) < 20 for n,y in current.items()):
                return
            previous = current
            check(not self.ctx.tasker.stopping and self.ctrl.post_swipe(356,a,356,b,650).wait().succeeded, '滑动失败')
            time.sleep(1.3)
        raise ValueError('未确认列表边界')

    def scan(self, hits):
        for _ in self.pages(False):
            pass
        own, enemies, excluded = set(), {}, set(hits)
        last_seen = {}
        for page, (s, rows) in enumerate(self.pages(True)):
            own.update((r.name,r.power) for r in s.rows(True))
            for row in rows:
                previous = last_seen.get(row.name)
                if (not row.hp or (previous is not None and
                        (previous != page-1 or enemies[row.name].power != row.power
                         or row.y > enemies[row.name].y + 30))):
                    excluded.add(row.name)
                last_seen[row.name] = page
                enemies[row.name] = row
        check(len(own) == 1, f'本人身份未确认 {own}')
        name, value = own.pop()
        check(all(actor == name for actor in hits.values()), '记录与本人不符')
        choices = rank(enemies.values(), value, excluded, self.strategy, self.weak, self.wounded)
        log(name, value, '万，已识别敌方', len(enemies), '可选', len(choices), '推荐', choices[:3])
        return name, choices

    def battle(self, target):
        started = False
        for _ in range(95):
            time.sleep(2)
            s = self.read()
            if '对战参与奖励' in s.text and '点击空白处关闭' in s.text:
                log(target.name, s.area(140,655,590,785))
                self.tap(360,1203)
                return
            if s.field():
                return
            if not started and '战斗准备倒计时' in s.text and '开始战斗' in s.area(270,920,450,990):
                started = True
                self.tap(360,958)
        raise ValueError('战斗超时，等待核对')

    def play(self):
        gate = self.read()
        if not gate.gate() or '公会战' not in gate.area(0,250,260,400):
            return log('入口未开放')
        self.tap(105,360)
        stale = 0
        confirmed = {}
        while available(self.now()):
            front = self.read()
            if '进入对战' not in front.area(270,955,450,1020) or '对战结束' not in front.area(230,890,480,940):
                return log('未进入对战期')
            match = re.fullmatch(r'(\d{1,2}):([0-5]\d):([0-5]\d)后',front.one(215,835,505,889))
            check(match, '倒计时未知')
            h,m,s = map(int,match.groups())
            deadline = time.monotonic()+3600*h+60*m+s
            if deadline-time.monotonic() < 180:
                return log('剩余时间不足')
            left = front.badge()
            self.tap(360,990)
            hits = self.history()
            log('已进攻',list(hits),'剩余',left)
            check(confirmed.items() <= hits.items(), '个人记录发生冲突')
            check(len(hits)+(left or 0) == 3, '角标与个人记录不符')
            if len(hits) >= self.limit:
                return log('达到本场上限')
            name, choices = self.scan(hits)
            if self.mode == 'preview' or not choices:
                return log('仅预览' if self.mode == 'preview' else '无合适对手')
            target = choices[0]
            for screen, rows in self.pages(False):
                found = [r for r in rows if r.name == target.name and r.hp and r.power == target.power and r.y > 285]
                if len(found) == 1:
                    target = found[0]
                    break
            else:
                check(stale < 1, '目标失效')
                stale += 1
                self.tap(72,1217)
                continue
            self.tap(555,target.y-70)
            self.read().verify(target,left)
            now = self.now()
            check(self.mode == 'attack' and available(now) and deadline-time.monotonic() > 180 and
                  now.hour*60+now.minute < 1317, '禁止提交')
            path = STATE / (str(now.date())+'-'+hashlib.sha256(name.encode()).hexdigest()[:20]+'.json')
            reconcile(path,hits)
            save(path,hits,target.name)
            self.tap(360,1060)
            self.battle(target)
            after = self.history()
            check(after == {**hits,target.name:name}, '未核实进攻记录')
            self.tap(72,1217)
            result = self.read()
            check('进入对战' in result.text and (result.badge() or 0) == left-1, '未核实扣次')
            save(path,after)
            confirmed = after
            log('确认进攻',target.name,'剩余',left-1)
            if len(after) >= self.limit:
                return log('达到本场上限')

    def recover(self):
        for _ in range(5):
            s = self.read()
            if s.gate():
                return True
            if '进攻对手' in s.text or ('对战记录' in s.text and '我的记录' in s.text):
                self.tap(355,1210)
            elif s.field() or ('公会战' in s.area(0,0,230,90) and '防守方案' in s.text):
                self.tap(72,1217)
            else:
                return False
        return False


class GuildWar(CustomAction):
    def run(self, context, argv):
        try:
            session = Session(context)
            if session.mode == 'off' or not available(session.now()):
                return True
            check(session.mode in ('preview','attack') and session.limit in (1,2,3)
                  and session.strategy in ('safe','reward','finish'), '配置异常')
            with QuotaJournal(STATE/'session').exclusive_run():
                try:
                    session.play()
                except Exception as exc:
                    log('暂停',exc)
                return session.recover()
        except Exception as exc:
            log('停止',exc)
            return False
