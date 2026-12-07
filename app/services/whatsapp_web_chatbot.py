"""Conversation policy for WhatsApp Web. No proactive bot messages or retry."""
import time
from types import SimpleNamespace
from ..models import Company, Store, Conversation, ConversationChannel, GlobalSetting, Message, WhatsAppWebThread, WhatsAppPilotMessage

PAUSE_SECONDS = 8 * 60 * 60

def config_key(account):
    return "wa_web_bot_config_" + account

def config(db, account):
    row = db.get(GlobalSetting, config_key(account))
    value = dict(row.value or {}) if row else {}
    return {"enabled": bool(value.get("enabled")), "company_ids": list(value.get("company_ids") or [])}

def selected_stores(db, account):
    value = config(db, account)
    if not value["enabled"] or not value["company_ids"]:
        return []
    return [r[0] for r in db.query(Store.id).join(Company, Store.company_id == Company.id).filter(
        Company.id.in_(value["company_ids"]), Company.is_active.is_(True)).order_by(Store.id).all()]

def thread(db, account, recipient):
    return db.get(WhatsAppWebThread, (account, recipient))

def new_thread(db, account, recipient, *, origin, now, inbound_seen=False):
    row = thread(db, account, recipient)
    if row is None:
        row = WhatsAppWebThread(account=account, recipient=recipient)
        db.add(row)
    row.origin = origin
    row.mode = "timed" if origin == "outbound" else "auto"
    row.pause_until = now + PAUSE_SECONDS if origin == "outbound" else 0
    row.inbound_seen = bool(row.inbound_seen or inbound_seen)
    row.conversation_id = None
    row.updated_at = now
    return row

def manual_send(db, account, recipient, now):
    row = thread(db, account, recipient)
    if row is None or row.mode == "closed":
        row = new_thread(db, account, recipient, origin="outbound", now=now)
    return row

def register_inbound(db, account, recipient, now, *, admit=False):
    row = thread(db, account, recipient)
    if row is None:
        # Histories from earlier UI versions do not reliably distinguish human
        # and system alerts. Conservatively pause old outgoing-led histories.
        first = db.query(WhatsAppPilotMessage).filter_by(account=account, recipient=recipient).order_by(
            WhatsAppPilotMessage.id).first()
        origin = "outbound" if first and first.direction == "outbound" else "inbound"
        row = new_thread(db, account, recipient, origin=origin, now=now, inbound_seen=admit)
    elif row.mode == "closed":
        row = new_thread(db, account, recipient, origin="inbound", now=now, inbound_seen=admit)
    row.inbound_seen = bool(row.inbound_seen or admit)
    row.updated_at = now
    return row

def effective_mode(row, now):
    if row is None:
        return "new"
    if row.mode == "timed" and now >= row.pause_until:
        return "auto"
    return row.mode

def view(row, now):
    return {"origin":row.origin if row else "", "bot_mode":effective_mode(row,now),
            "pause_until":row.pause_until if row and effective_mode(row,now)=="timed" else 0}

def run_tree(db, account, recipient, provider_id, text, store_ids, now):
    # Use the existing global entry, company identification, decision trees,
    # human handoff and tickets, but identify Web as a distinct device/channel.
    from ..routers import local_bridge, global_entry_sequence_patch
    data = local_bridge.LocalInbound(
        package_name="com.whatsapp.w4b", device_id="web:"+account,
        notification_key=provider_id, post_time=int(now*1000),
        sender=recipient, sender_key="web:"+account+":"+recipient,
        text=text, selected_store_ids=store_ids, can_reply=True,
        metadata={"transport":"whatsapp_web", "account":account})
    result = global_entry_sequence_patch.global_entry_sequence_inbound(
        data=data, operator=SimpleNamespace(username="whatsapp-web-chatbot"), db=db)
    cid = result.get("conversation_id")
    if cid:
        channel = db.query(ConversationChannel).filter_by(conversation_id=cid).first()
        if channel:
            channel.phone_number_id = "web:"+account
        inbound = db.query(Message).filter_by(conversation_id=cid,provider_message_id=local_bridge._provider_message_id(data)).first()
        if inbound:
            inbound.raw_payload = {**(inbound.raw_payload or {}), "provider":"whatsapp_web", "transport":"whatsapp_web"}
    mid = result.get("outbound_message_id")
    if mid:
        message = db.get(Message, mid)
        if message:
            message.raw_payload = {**(message.raw_payload or {}), "transport":"whatsapp_web",
                                   "delivery_status":"requested" if result.get("should_reply") else "suppressed"}
    db.commit()
    return result

def finish(db, row):
    # Finish only the Web conversation, not associated support tickets.
    if row.conversation_id:
        conversation = db.get(Conversation,row.conversation_id)
        if conversation:
            conversation.status = "closed"
            conversation.state = "fin"
    row.mode = "closed"
    row.pause_until = 0
    row.updated_at = time.time()
