"""Advance bond adventure from the dispatch map, stopping at the first loss."""
import json
import re
import time

from maa.custom_action import CustomAction
from collab_activity import ContextController, _capture
from navigation_guard import locate


class Challenge:
    def __init__(self, context):
        self.ctx = context
        self.ctrl = ContextController(context)

    def frame(self):
        if self.ctx.tasker.stopping:
            raise RuntimeError('任务已停止')
        return _capture(self.ctrl)

    def tap(self, x, y):
        if self.ctx.tasker.stopping or not self.ctrl.post_click(x, y).wait().succeeded:
            raise RuntimeError('点击失败或任务已停止')
        time.sleep(.9)

    def hit(self, f, name):
        return bool(locate(self.ctx, 'AdventureChallenge'+name, f))

    def rows(self, f, name):
        result = self.ctx.run_recognition('AdventureChallenge'+name, f)
        return {re.sub(r'\s+', '', row.text): row.box
                for row in getattr(result, 'all_results', []) or [] if row.score >= .78}

    def on_map(self, f):
        return bool(locate(self.ctx, 'AdventurePage', f)
                    and locate(self.ctx, 'AdventureReturnForVerification', f))

    def map_state(self):
        until = time.monotonic()+20
        while time.monotonic() < until:
            f = self.frame()
            if self.on_map(f):
                if self.hit(f, 'End'):
                    return True, None
                if self.hit(f, 'Button'):
                    stages = [int(m[1]) for s in self.rows(f, 'Stage')
                              if (m := re.fullmatch(r'第(\d+)关', s))]
                    return False, stages[0] if len(stages) == 1 else None
            time.sleep(.6)
        raise RuntimeError('无法核实羁绊冒险地图和挑战入口')

    def fight(self):
        self.won_stage = None
        self.tap(296, 1097)
        until = time.monotonic()+25
        started = skipped = False
        victory = False
        while time.monotonic() < until:
            f = self.frame()
            if not started:
                if self.hit(f, 'Start'):
                    self.tap(360, 955)
                    started = True
                    until = time.monotonic()+150
                time.sleep(.4)
                continue
            if not skipped and self.hit(f, 'Round') and not self.hit(f, 'Start'):
                self.tap(48, 922)
                skipped = True
                continue
            result = self.rows(f, 'Result')
            footer = self.rows(f, 'Footer')
            if {'战斗失败','挑战失败'} & result.keys() and '重新挑战' in footer:
                stage = next((s for s in result if re.search(r'\d+-\d+', s)), '当前关卡')
                print(f'[羁绊冒险] {stage} 战败，停止推关，不重复挑战', flush=True)
                self.tap(72, 1215)
                return False
            if {'战斗胜利','挑战成功','挑战胜利','通关成功','获得奖励'} & result.keys():
                victory = True
                stages = [(int(m[1]), int(m[2])) for text in result
                          if (m := re.search(r'(\d+)-(\d+)$', text))]
                if len(stages) == 1:
                    self.won_stage = stages[0]
            if self.on_map(f):
                return True
            if victory:
                if any(re.search('购买|晨星|消耗|钻石', s) for s in (*result, *footer)):
                    raise RuntimeError('结算出现消费提示')
                if any('点击空白' in s for s in (*result, *footer)):
                    self.tap(356, 856)
                elif '领取奖励' in footer:
                    x,y,w,h = footer['领取奖励']
                    self.tap(x+w//2, y+h//2)
                else:
                    self.tap(72, 1215)
                victory = False
            time.sleep(.6)
        raise RuntimeError('等待战斗开始或结算超时')

    def advance(self):
        deadline = time.monotonic()+600
        complete, stage = self.map_state()
        chapter = None
        for _ in range(10):
            if complete or time.monotonic() >= deadline:
                break
            if stage is not None:
                print(f'[羁绊冒险] 地图进度第 {stage} 关，挑战下一关', flush=True)
            won = self.fight()
            complete, after = self.map_state()
            if not won or complete:
                return
            win = getattr(self, 'won_stage', None)
            if (stage == 20 and after == 1 and win and win[1] == 1
                    and win[0] >= 2 and (chapter is None or win[0] == chapter + 1)):
                print(f'[羁绊冒险] 已跨章至 {win[0]}-1', flush=True)
            elif stage is None or after is None or after <= stage:
                raise RuntimeError('未核实关卡推进，停止重复挑战')
            if win and win[1] == after:
                chapter = win[0]
            print(f'[羁绊冒险] 已推进至第 {after} 关', flush=True)
            stage = after


class AdventureChallenge(CustomAction):
    def run(self, context, argv):
        try:
            if json.loads(argv.custom_action_param or '{}').get('enabled') is True:
                Challenge(context).advance()
            return True
        except Exception as exc:
            print(f'[羁绊冒险] 挑战中止：{exc}', flush=True)
            return False
