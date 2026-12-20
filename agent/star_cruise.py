"""Star cruise for MuMu. Adapted from gaofeng21cn/zjcs-auto (MIT)."""
import re
import time
import cv2
import numpy as np

from world_explorer import StarCruiseStats, _tap
from cruise_route import is_zone, quest_card
from world_bridge import _is_on_home_screen


def badge(frame, x, y, radius=20):
    hsv = cv2.cvtColor(frame[y-radius:y+radius,x-radius:x+radius], cv2.COLOR_BGR2HSV)
    h,s,v = cv2.split(hsv)
    return np.count_nonzero(((h <= 10) | (h >= 170)) & (s > 150) & (v > 150)) > 38


def button(items, pattern, top=0, bottom=1280, left=0, right=720):
    return next(((x+w//2, y+h//2) for t,(x,y,w,h) in sorted(items,key=lambda i:i[1][1])
                 if left <= x <= right and top <= y <= bottom and re.fullmatch(pattern,t)),None)


def story_choice(items, frame):
    # A damaged transmission may contain literal '%' in its narrative.
    for t,(x,y,w,h) in sorted(items,key=lambda i:i[1][1]):
        if 905 <= y <= 1120 and 105 <= x <= 500 and len(t)>=2 and not re.search(
                '记录|领取|下一页|做出|获得|消耗|花费|购买|放弃|所有远航', t):
            if frame[y+h//2,115:142,:3].mean() > 170:
                return x+w//2,y+h//2


def run_star_cruise(sess, max_clears=10, claim_quests=True, enter_world_on_pause=False):
    stats = StarCruiseStats()
    gift_checked = False
    returning = False
    last_action = None
    repeats = unknown = 0
    story_claim = gift_claim = False
    entered = False
    quest_claim = False
    lever_from = None
    quick_from = None
    finishing = False
    leaving_activities = False
    for step in range(220):
        frame = sess.post_screencap().wait().get()
        items = sess.ocr(frame)
        text = ' '.join(t for t,(x,y,w,h) in items if not t.startswith(('[界域]','[公会]')))
        title = ''.join(t for t,(x,y,w,h) in items if x < 250 and y < 100)
        if re.search('购买|充值|是否消耗|花费|支付|付费|兑换|消耗.*(?:钻石|晨星|体力)', text):
            stats.stop_reason = '消费提示，已停止'
            return stats
        action = point = None
        delay = 1.25
        if '快速清图中' in text or '加载中' in text:
            time.sleep(1.5)
            continue
        if '点击空白' in text or ('获得奖励' in text and '领取奖励' not in text):
            action,point = '关闭奖励', (355,1180)
        elif '清图完成' in text and button(items,'确定|领取奖励|继续',700):
            action,point = '确认清图完成',button(items,'确定|领取奖励|继续',700)
            if quick_from:
                stats.clears += 1
                quick_from = None
        elif '航行记录' in title:
            claim = button(items,'领取奖励|领取',850)
            choice = story_choice(items,frame)
            page = button(items,'下一页|继续',840)
            if claim and claim_quests:
                action,point = '领取航行记录奖励',claim
                story_claim = True
            elif not sess.story:
                stats.stop_reason = '剧情暂停'
                return stats
            elif choice:
                action,point = '航行记录选择首项',choice
                delay = .9
            elif page:
                action,point = '航行记录翻页',page
            elif not claim:
                action = '上滑航行记录'
            else:
                stats.stop_reason = '已关闭领奖'
                return stats
        elif '巡游馈赠' in title:
            claim = button(items,'领取|可领取|领取奖励',100,1100,450)
            if gift_claim and (not claim or claim != gift_claim or '已领取' in text):
                stats.gifts_claimed += 1
                gift_claim = False
            if claim and claim_quests:
                action,point = '领取巡游馈赠',claim
                gift_claim = claim
            elif '未达成' in text or '已领取' in text or not claim_quests:
                gift_checked = True
                action,point = '返回巡游', (292,1217)
        elif '星海巡游' in title and '巡游' in text and '馈赠' in text:
            miles = next((t for t,(x,y,w,h) in items if 215<=x<=350 and 890<=y<=975 and re.fullmatch(r'\d{4}',t)),None)
            if story_claim and not badge(frame,547,889):
                stats.story_logs_resolved += 1
                story_claim = False
            if miles and (not stats.milestones_seen or stats.milestones_seen[-1]!=miles):
                stats.milestones_seen.append(miles)
                gift_checked = False
                print('[星海巡游] 里程',miles,flush=True)
            if miles and lever_from and int(miles)>int(lever_from):
                lever_from = None
                stats.advances += 1
            quick = button(items,'.*快速完成.*',735,955,0,300)
            if quick_from and miles and (miles != quick_from or (not quick and badge(frame,644,1026))):
                stats.clears += 1
                quick_from = None
            at_limit = stats.advances + stats.clears >= max_clears
            if badge(frame,547,889) and (claim_quests or sess.story):
                action,point = '打开航行记录',(508,912)
            elif quick and not at_limit and miles and quick_from is None and not lever_from:
                action,point = '快速完成',quick
                quick_from = miles
                delay = 2
            elif not gift_checked and claim_quests and (at_limit or not badge(frame,644,1026) or badge(frame,687,1198)):
                action,point = '检查巡游馈赠',(565,1218)
            elif at_limit:
                stats.stop_reason = '达到推进上限'
                finishing = True
            elif miles and badge(frame,644,1026) and not lever_from and not quick_from:
                action,point = '启动航行',(546,1032)
                lever_from = miles
                delay = 4
            elif miles and not lever_from and not quick_from:
                if enter_world_on_pause and not entered:
                    action,point = '进入当前星域',(360,480)
                    entered = True
                    delay = 3.5
                elif not entered:
                    stats.stop_reason = '当前星域没有快速完成入口'
                    finishing = True
            if finishing:
                if not claim_quests:
                    return stats
                action,point = '退出巡游',(72,1216)
        elif is_zone(items, entered):
            stats.entered_world = True
            stats.stop_reason = '进入星域地图'
            if enter_world_on_pause:
                return stats
            if not returning and sess.match(frame,['button/leave_button1.png','button/leave_button2.png'],
                                             [0,1150,160,130],.78):
                action,point = '未启用跑图，返回家园',(72,1217)
                finishing = returning = True
                delay = 3.5
        elif (button(items,'世界',1180,1280,540)
              and button(items,r'虚空里程\s*\d*',1030,1175,470)):
            if finishing:
                action,point = '返回家园复核探索任务',(360,1230)
            else:
                action,point = '从世界飞船进入星海巡游',(586,1080)
            delay = 2
        elif _is_on_home_screen(sess,frame):
            leaving_activities = False
            progress, reward = quest_card(items)
            if quest_claim and progress != 100:
                stats.quests_claimed += 1
                quest_claim = False
            if claim_quests and progress == 100 and not quest_claim:
                action,point = '领取探索任务',reward
                quest_claim = True
            elif quest_claim:
                stats.stop_reason = '未确认家园领奖结果'
                return stats
            elif finishing:
                if (not enter_world_on_pause and progress is not None and progress < 100
                        and stats.stop_reason == '当前星域没有快速完成入口'
                        and not (stats.advances or stats.clears or stats.quests_claimed
                                 or stats.story_logs_resolved or stats.gifts_claimed)):
                    stats.stop_reason = f'跑图未执行：探索进度 {progress}/100，请开启「巡游后继续跑图」'
                return stats
            else:
                # The quest arrow may teleport directly to the active anchor.
                action,point = '从家园打开世界',(641,1230)
                delay = 2
        elif ('取消' in text and re.search('是否(?:立即)?前往[<《「]?(?:深空锚地|星海巡游)',text)
              and not re.search('晨星|钻石|费用|消耗',text)):
            if '深空锚地' in text and not enter_world_on_pause:
                point = button(items,'取消',650,820,0,300)
                if point:
                    action = '当前任务需跑图，取消传送'
            else:
                point = button(items,'确定|确认|前往',650,820,370)
                action = '确认进入巡游' if point else None
                delay = 3.5
        elif (not stats.milestones_seen and not entered and not finishing
              and not re.search('取消|确定|确认|是否|匹配中|战斗中', text)
              and len({'日常副本','素材秘境','地图探索','羁绊冒险','每日活动','每周活动'}
                      .intersection(t for t,_ in items)) >= 3):
            # Material runs leave the activity list open. Only use a matched
            # bottom tab, then wait for the normal home check on a fresh frame.
            if not leaving_activities:
                home = sess.match(frame, ['button/home.png'], [3,1147,714,133], .85)
                if home:
                    x,y,w,h = home
                    action,point = '从活动列表返回家园',(x+w//2,y+h//2)
                    leaving_activities = True
                    delay = 1.5
        elif sess.story and stats.milestones_seen and button(items,'点击继续|点击屏幕继续|下一页',850):
            action,point = '推进巡游剧情',button(items,'点击继续|点击屏幕继续|下一页',850)
        if not action:
            unknown += 1
            if unknown >= 6:
                stats.stop_reason = '活动列表返回后未确认家园' if leaving_activities else '当前页面或推进结果未能确认'
                return stats
            time.sleep(1)
            continue
        unknown = 0
        fingerprint = action,point,title,tuple(t for t,(x,y,w,h) in items if 350<=y<=1100)
        repeats = repeats+1 if fingerprint==last_action else 0
        last_action = fingerprint
        if repeats >= 2:
            stats.stop_reason = '操作后页面未变化：'+action
            return stats
        print('[星海巡游]',action,flush=True)
        if point:
            _tap(sess,*point,jitter=0)
        else:
            sess.post_swipe(360,950,360,500,350).wait()
        time.sleep(delay)
    stats.stop_reason = '达到界面检查上限'
    return stats
