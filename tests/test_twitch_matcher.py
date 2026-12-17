from models import ChatMessage
from services.twitch_matcher import (
    estimate_twitch_offset,
    extract_twitch_handles_from_text,
    guess_twitch_channels,
)


def test_extract_and_guess_twitch_handles():
    desc = "Watch me live at https://www.twitch.tv/coolstreamer every night!"
    assert extract_twitch_handles_from_text(desc) == ["coolstreamer"]
    guesses = guess_twitch_channels("CoolStreamer VODs", desc)
    assert guesses[0] == "coolstreamer"


def test_estimate_twitch_offset_recovers_intro_trim():
    # YouTube stream has a burst at t=100s; Twitch VOD had a 60s intro so burst is at t=160s
    # Offset added to Twitch timestamps should be roughly -60s.
    yt_msgs = [ChatMessage(timestamp=float(t), text="hi", source="youtube_chat") for t in range(0, 300, 15)]
    for i in range(40):
        yt_msgs.append(ChatMessage(timestamp=100.0 + (i % 10), text="KEKW 😂", source="youtube_chat"))

    tw_msgs = [ChatMessage(timestamp=float(t), text="hi", source="twitch_chat") for t in range(0, 360, 15)]
    for i in range(40):
        tw_msgs.append(ChatMessage(timestamp=160.0 + (i % 10), text="LULW", source="twitch_chat"))

    offset = estimate_twitch_offset(yt_msgs, tw_msgs, duration=300.0, max_shift_sec=200.0)
    assert -70.0 <= offset <= -50.0
