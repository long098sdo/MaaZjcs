"""Run each guild activity once. Never replay a donation after a partial result."""
import time

from maa.custom_action import CustomAction
from collab_activity import ContextController, _capture
from navigation_guard import locate


STAGES = (
    ('挂机奖励', ('GuildIdleReward',), ()),
    ('捐赠', ('GuildHome', 'GuildHallImage'), ('right', 'left', 'right')),
    ('田园', ('Farmland',), ('left', 'right')),
    ('鸡舍', ('HenHouse',), ('right', 'left')),
    ('讨伐', ('GuildGate',), ('right', 'left')),
)


def run_node(context, entry, override=None):
    job = context.run_task(entry, override or {})
    return bool(job and job.status.succeeded)


def find_activity(context, controller, nodes, directions):
    # The second rightward pass uses shorter swipes to sample different positions.
    for turn, direction in enumerate(directions or (None,)):
        if turn == 2:
            print('[公会] 未确认大厅，缩短滑动距离重新搜索', flush=True)
        for step in range(9):
            if context.tasker.stopping:
                return None
            # Allow the map to settle after a swipe, without moving on an unknown page.
            for attempt in range(3):
                frame = _capture(controller)
                if locate(context, 'VerifyGuildEntry', frame):
                    break
                if context.tasker.stopping:
                    return None
                if attempt < 2:
                    time.sleep(.5)
            else:
                return None
            for node in nodes:
                if locate(context, node, frame):
                    return node
            if not direction:
                if step >= 2:
                    return None
                time.sleep(.6)
                continue
            edge = 'GuildRightEdge' if direction == 'right' else 'GuildLeftEdge'
            if step == 8 or locate(context, edge, frame):
                break
            start, end = (500,250) if direction == 'right' else (250,500)
            if turn == 2:
                end = 350
            if not controller.post_swipe(start,500,end,500,350).wait().succeeded:
                return None
            time.sleep(.8)
    return None


class GuildStages(CustomAction):
    def run(self, context, argv):
        controller = ContextController(context)
        failed = []
        recover = True
        for name, nodes, directions in STAGES:
            if context.tasker.stopping:
                return False
            try:
                if recover or not locate(context,'VerifyGuildEntry',_capture(controller)):
                    if not run_node(context, 'GuildPrepareMain'):
                        print('[公会] 未能安全返回公会，停止操作',flush=True)
                        return False
                node = find_activity(context,controller,nodes,directions)
                if node == 'GuildHallImage':
                    print('[公会] 使用大厅建筑图像定位',flush=True)
                # A fresh recognition is required by the pipeline before any click.
                if node and run_node(context, 'GuildStageStart', {'GuildStageStart':{'next':[node]}}):
                    recover = False
                    continue
                recover = bool(node)
                reason = '执行或复核失败' if node else '未找到入口'
            except Exception as exc:
                recover = True
                reason = str(exc)
            failed.append(name)
            print(f'[公会] {name}：{reason}，继续检查其他项目',flush=True)
        if context.tasker.stopping:
            return False
        verified = run_node(context, 'VerifyGuildCompleted')
        if failed:
            print('[公会] 未完成：' + '、'.join(failed),flush=True)
        return verified and not failed
