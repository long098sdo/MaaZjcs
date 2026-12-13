"""Count a refresh only after the game's remaining counter decreases."""
import re
import time
from maa.custom_action import CustomAction
from collab_activity import ContextController, _capture, _click_box


def remaining(detail):
    if not detail or not detail.hit:
        return None
    text = str(getattr(detail.best_result, 'text', '')).strip()
    return int(text) if re.fullmatch(r'10|[0-9]', text) else None


class StoreBulkPurchase(CustomAction):
    def run(self, context, argv):
        controller = ContextController(context)

        def read(frame, node):
            detail = context.run_recognition(node, frame)
            return detail if detail and detail.hit else None

        def price(frame):
            detail = read(frame, 'GroceryBulkPrice')
            return detail.best_result.text.strip() if detail else None

        try:
            frame = _capture(controller)
            button = read(frame, 'GroceryBulkButton')
            before = price(frame)
            if not button or before is None:
                print('[商店购买] 未确认一键购买按钮和金额，停止', flush=True)
                return False
            if before == '0':
                print('[商店购买] 本轮一键购买金额为 0，无需购买', flush=True)
                return True
            if not _click_box(controller, button.box):
                return False
            stable = 0
            reward_dismissed = False
            for _ in range(16):
                time.sleep(.55)
                frame = _capture(controller)
                gold_offer = read(frame, 'CancelStoreGoldOffer')
                if gold_offer or read(frame, 'GroceryInsufficientGold'):
                    if gold_offer and not _click_box(controller, gold_offer.box):
                        return False
                    for _ in range(8):
                        time.sleep(.5)
                        frame = _capture(controller)
                        if read(frame, 'CancelStoreGoldOffer'):
                            continue
                        if read(frame, 'GroceryBulkButton') and read(frame, 'Treasure'):
                            if not context.override_next('GroceryRoundResult', ['Treasure']):
                                return False
                            print('[商店购买] 罗拉不足，已结束杂货购买和刷新，继续宝库', flush=True)
                            return True
                    print('[商店购买] 未确认已回到杂货页，停止操作', flush=True)
                    return False
                reward = read(frame, 'ReceivePrize')
                if reward and not reward_dismissed:
                    if not _click_box(controller, reward.box):
                        return False
                    reward_dismissed = True
                stable = stable + 1 if read(frame, 'GroceryBulkButton') and price(frame) == '0' else 0
                if stable >= 2:
                    print(f'[商店购买] 一键购买已复核，本轮剩余金额 {before} → 0', flush=True)
                    return True
            print('[商店购买] 未确认本轮购买完成，停止刷新', flush=True)
            return False
        except Exception as exc:
            print(f'[商店购买] 一键购买复核失败：{exc}', flush=True)
            return False


class StoreRefresh(CustomAction):
    def run(self, context, argv):
        controller = ContextController(context)
        def read():
            return remaining(context.run_recognition('GroceryRefreshCounter', _capture(controller)))
        try:
            before = read()
            if before is None or before <= 0:
                print('[商店刷新] 无法确认可刷新次数，停止', flush=True)
                return False
            # Exact centre of the visible “刷新” label, not the broad header.
            if not controller.post_click(545, 118).wait().succeeded:
                return False
            stable = 0
            for _ in range(10):
                time.sleep(0.5)
                after = read()
                stable = stable + 1 if after == before - 1 else 0
                if stable >= 2:
                    print(f'[商店刷新] 已确认剩余次数 {before} → {after}', flush=True)
                    return True
                if after is not None and after != before and after != before - 1:
                    break
            # Never click again after an ambiguous result: avoid extra purchases
            # or refreshes. A failed verification must fail the whole task.
            print('[商店刷新] 次数未确认减少，停止；不计为完成、不重复刷新', flush=True)
            return False
        except Exception as exc:
            print(f'[商店刷新] 复核失败：{exc}', flush=True)
            return False
