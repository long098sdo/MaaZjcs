"""In-process MaaFramework adapter for the 720 x 1280 exploration engines."""
import time
from collab_activity import ContextController, _capture


class Completed:
    def __init__(self, frame=None):
        self.frame = frame

    def wait(self):
        return self

    def get(self):
        return self.frame


class MaaSession:
    def __init__(self, context, seconds):
        self.ctx = context
        self.controller = self
        self.ctrl = ContextController(context)
        self.deadline = time.monotonic() + seconds
        self.last = None
        self.cached = None

    def check(self):
        if self.ctx.tasker.stopping:
            raise RuntimeError('已停止')
        if time.monotonic() > self.deadline:
            raise RuntimeError('探索超时，停止本次操作')

    def post_screencap(self):
        self.check()
        frame = _capture(self.ctrl)
        if frame.shape[:2] != (1280,720):
            raise RuntimeError('探索需要竖屏 720×1280 逻辑分辨率')
        self.last, self.cached = frame, None
        return Completed(frame)

    def post_click(self, x, y):
        self.check()
        if not (0 < x < 720 and 0 < y < 1280):
            raise RuntimeError('点击位置越界')
        if not self.ctrl.post_click(int(x),int(y)).wait().succeeded:
            raise RuntimeError('点击失败')
        return Completed()

    def post_swipe(self, x, y, u, v, ms):
        self.check()
        if not self.ctrl.post_swipe(int(x),int(y),max(1,min(718,int(u))),max(1,min(1278,int(v))),int(ms)).wait().succeeded:
            raise RuntimeError('滑动失败')
        return Completed()

    def ocr(self, frame, roi=None):
        self.check()
        if roi is None and frame is self.last and self.cached is not None:
            return self.cached
        name = 'ExploreCrop' if roi else 'ExploreText'
        override = {name:{'recognition':{'param':{'roi':list(roi)}}}} if roi else {}
        data = self.ctx.run_recognition(name,frame,override)
        rows = [(i.text.strip(),tuple(i.box)) for i in getattr(data,'all_results',[]) or []
                if i.score >= .60 and i.text.strip()]
        if roi is None and frame is self.last:
            self.cached = rows
        return rows

    def match(self, frame, templates, roi, threshold):
        self.check()
        node = 'ExploreTemplate'
        data = self.ctx.run_recognition(node,frame,{node:{'recognition':{'param':{
            'template':templates,'roi':roi,'threshold':[threshold]*len(templates)}}}})
        return tuple(data.box) if data and data.hit else None


def _is_on_home_screen(sess, frame):
    if not any(t == '家园' and y > 1150 for t,(x,y,w,h) in sess.ocr(frame)):
        return False
    result = sess.ctx.run_recognition('GameAlreadyRunningMainTab', frame)
    return bool(result and result.hit)


def recover_to_home(sess, timeout_sec=14):
    sess.check()
    result = sess.ctx.run_task('NavigationRecovery')
    return bool(result and result.status.succeeded)
