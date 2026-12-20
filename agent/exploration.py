"""Task and options shared by world exploration and star cruise."""
import json
import re
import traceback
import time

from maa.custom_action import CustomAction
from local_vlm_rescue import VlmRescueConfig
from world_bridge import MaaSession, _is_on_home_screen
from star_cruise import run_star_cruise
from cruise_route import AtCockpit, follow_route
from world_explorer import run_world_explorer, _parse_coords, _read_stamina_tight


def setting(ctx,key):
    prefix = 'Cruise' if key in ('claim','follow','limit') else 'Explore'
    raw = ctx.get_node_data(prefix+key.title())['attach'][key]
    if key in ('vision','claim','follow','story'):
        if type(raw) is not bool:
            raise ValueError('开关无效 '+key)
        return raw
    if key == 'model':
        if not re.fullmatch(r'[a-zA-Z0-9._/-]{1,100}', raw):
            raise ValueError('模型名无效')
        return raw
    bounds = {'reserve':(0,1200),'limit':(1,40),'minutes':(1,15),'losses':(1,5),'port':(1,65535)}
    low,high = bounds[key]
    if not str(raw).isdigit() or not low <= int(raw) <= high:
        raise ValueError('参数超出范围 '+key)
    return int(raw)


class Exploration(CustomAction):
    def run(self,context,argv):
        try:
            mode = json.loads(argv.custom_action_param)['mode']
            if mode not in ('star','world'):
                raise ValueError('未知探索任务')
            minutes = setting(context,'minutes')
            sess = MaaSession(context,1080 if mode=='star' else minutes*60+30)
            sess.story = setting(context,'story')
            if mode == 'star':
                follow = setting(context,'follow')
                remaining = setting(context,'limit')
                claim = setting(context,'claim')
                deadline = None
                print('[星海巡游] 巡游后继续跑图' + ('已开启' if follow else '已关闭，仅检查巡游和奖励'),flush=True)
            while mode == 'star':
                s = run_star_cruise(sess,remaining,claim,follow)
                print(f'[星海巡游] {s.stop_reason}，里程 {s.milestones_seen}，航行 {s.advances}，快速完成 {s.clears}，记录 {s.story_logs_resolved}，馈赠 {s.gifts_claimed}，任务 {s.quests_claimed}',flush=True)
                if not (s.entered_world and follow):
                    return s.stop_reason in ('达到推进上限','当前星域没有快速完成入口','剧情暂停','已关闭领奖','进入星域地图')
                if deadline is not None and not (s.advances or s.clears):
                    print('[星海巡游] 传送后未推进里程，停止重复进图',flush=True)
                    return False
                if deadline is None:
                    deadline = min(sess.deadline, time.monotonic()+minutes*60)
                    sess.deadline = deadline
                remaining -= s.advances+s.clears
                result = follow_route(sess, (deadline-time.monotonic())/60, setting(context,'reserve'),
                                      claim,setting(context,'losses'),remaining)
                if not isinstance(result, AtCockpit):
                    return result
                remaining -= result.claimed
                if remaining <= 0:
                    return True
            frame = sess.post_screencap().get()
            rows = sess.ocr(frame)
            if _parse_coords(rows) is None and not _is_on_home_screen(sess,frame):
                raise RuntimeError('请先打开世界地图或家园')
            reserve = setting(context,'reserve')
            stamina = _read_stamina_tight(sess, frame)
            if stamina is None:
                raise RuntimeError('无法确认起始体力')
            if stamina <= reserve:
                print(f'[世界探索] 当前体力 {stamina}，保留 {reserve}，跳过',flush=True)
                return True
            vlm = None
            if setting(context,'vision'):
                port = setting(context,'port')
                vlm = VlmRescueConfig(enabled=True,base_url=f'http://127.0.0.1:{port}/v1',
                                      model=setting(context,'model'),max_calls_per_wave=5,timeout_sec=10)
            stats = run_world_explorer(sess, max_steps=minutes*20, max_minutes=minutes,
                                       min_stamina=reserve, max_defeats=setting(context,'losses'),
                                       initial_stamina=stamina, vlm_cfg=vlm)
            print(f'[世界探索] {stats.stop_reason}，移动 {stats.moves}，完成地图 {stats.maps_completed}，胜 {stats.wins} 败 {stats.defeats}，视觉请求 {stats.vlm_rescue_calls}',flush=True)
            return stats.stop_reason.startswith(('max_steps_reached','max_minutes_reached','min_stamina_reached',
                                                  'combat_power_wall','unlock_gate_wall','story_paused'))
        except Exception as exc:
            print('[探索] 已停止',exc,flush=True)
            traceback.print_exc()
            return False
