import json
import logging

from clash.client.hidden_notices import HiddenNotices, Notice


def test_no_notice_is_hidden_at_first(tmp_path):
    assert Notice.SPELL_WITHOUT_TARGETS not in HiddenNotices(tmp_path / "hidden_notices.json")


def test_hidden_notice_stays_hidden_after_a_restart(tmp_path):
    path = tmp_path / "hidden_notices.json"
    HiddenNotices(path).hide(Notice.SPELL_WITHOUT_TARGETS)

    assert Notice.SPELL_WITHOUT_TARGETS in HiddenNotices(path)
    assert json.loads(path.read_text(encoding="utf-8")) == ["spell_without_targets"]


def test_hiding_a_notice_twice_keeps_it_once(tmp_path):
    path = tmp_path / "hidden_notices.json"
    notices = HiddenNotices(path)

    notices.hide(Notice.SPELL_WITHOUT_TARGETS)
    notices.hide(Notice.SPELL_WITHOUT_TARGETS)

    assert json.loads(path.read_text(encoding="utf-8")) == ["spell_without_targets"]


def test_unreadable_file_shows_every_notice_and_says_why(tmp_path, caplog):
    path = tmp_path / "hidden_notices.json"
    path.write_text("{not json", encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        notices = HiddenNotices(path)

    assert Notice.SPELL_WITHOUT_TARGETS not in notices
    assert "hidden_notices.json" in caplog.text


def test_unknown_notices_in_the_file_are_left_out(tmp_path):
    path = tmp_path / "hidden_notices.json"
    path.write_text(json.dumps(["spell_without_targets", "from_a_newer_client"]), encoding="utf-8")

    assert Notice.SPELL_WITHOUT_TARGETS in HiddenNotices(path)


def test_notices_hidden_without_a_file_last_while_the_client_runs():
    notices = HiddenNotices(None)

    notices.hide(Notice.SPELL_WITHOUT_TARGETS)

    assert Notice.SPELL_WITHOUT_TARGETS in notices


def test_hidden_notice_can_be_shown_again_and_stays_so(tmp_path):
    path = tmp_path / "hidden_notices.json"
    notices = HiddenNotices(path)
    notices.hide(Notice.SKIP_MANA)
    notices.hide(Notice.ATTACK_FROM_MANA)

    notices.show(Notice.ATTACK_FROM_MANA)
    notices.show(Notice.AUTOMATIC_PAYMENT)

    again = HiddenNotices(path)
    assert Notice.SKIP_MANA in again
    assert Notice.ATTACK_FROM_MANA not in again
