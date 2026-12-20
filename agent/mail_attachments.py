"""Check both mailbox tabs, without interacting with read/delete controls."""
import time

from maa.custom_action import CustomAction
from collab_activity import ContextController, _capture
from navigation_guard import locate


def active_tab(frame):
    # Selected tab has a light background. Sample outside the text and badges.
    left = frame[270:294, 100:140].mean()
    right = frame[270:294, 390:430].mean()
    if abs(left-right) >= 100:
        return 0 if left > right else 1
    return None


def check_tab(context, controller, index, verify_only=False):
    name = ('邮件', '礼物信件')[index]
    switched = clicked = False
    clear = 0
    for _ in range(10):
        if context.tasker.stopping:
            return False
        frame = _capture(controller)
        if clicked and locate(context, 'ReceivePrize', frame):
            point = (360,375)
        elif not locate(context, 'MailPanel', frame) or active_tab(frame) is None:
            point = None
        elif active_tab(frame) != index:
            point = None if switched else ((212,278) if index == 0 else (500,278))
            switched = True
        else:
            claim = locate(context, 'GetMailPrize', frame)
            fallback = not claim and locate(context, 'MailClaimImage', frame)
            if claim or fallback:
                if verify_only:
                    print(f'[邮箱] 重新打开后{name}仍有附件',flush=True)
                    return False
                point = None if clicked else (500,1032)
                if not clicked:
                    source = '文字' if claim else '图像'
                    print(f'[邮箱] {name}通过{source}识别全部领取',flush=True)
                clicked = True
            elif any(locate(context, key, frame) for key in ('MailEmpty','MailReadOnly','LeaveMail')):
                clear += 1
                if clear == 2:
                    print(f'[邮箱] {name}已确认无可领附件',flush=True)
                    return True
                time.sleep(.45)
                continue
            else:
                point = None
        clear = 0
        if point and not controller.post_click(*point).wait().succeeded:
            return False
        time.sleep(1 if point else .5)
    print(f'[邮箱] 未能确认{name}已领完',flush=True)
    return False


class CheckMailAttachments(CustomAction):
    def run(self, context, argv):
        controller = ContextController(context)
        for verify_only in (False, True):
            if verify_only:
                icon = locate(context,'OpenMail',_capture(controller))
                if not icon or context.tasker.stopping:
                    print('[邮箱] 无法重新定位邮箱',flush=True)
                    return False
                box = icon.box
                if not controller.post_click(box.x+box.w//2,box.y+box.h//2).wait().succeeded:
                    return False
                time.sleep(1.5)
            for index in (0,1):
                if not check_tab(context, controller, index, verify_only):
                    return False
            if context.tasker.stopping or not locate(context,'MailPanel',_capture(controller)):
                return False
            if not controller.post_click(360,1155).wait().succeeded:
                return False
            time.sleep(1)
        return not locate(context,'MailPanel',_capture(controller))
