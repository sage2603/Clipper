from models import ChatMessage, TranscriptSegment
from services.highlight_engine import detect_highlights, parse_timestamp_from_comment


def test_parse_youtube_comment_timestamps():
    assert parse_timestamp_from_comment("12:34 bro fell off 😂😂") == [754.0]
    assert parse_timestamp_from_comment("1:02:05 hidden secret door!!") == [3725.0]


def test_comment_surge_and_laugh_emojis_detected():
    msgs = []
    # Low steady chat baseline across 300s
    for t in range(0, 300, 10):
        msgs.append(ChatMessage(timestamp=float(t), author="chatter", text="nice stream"))

    # Massive surge of laughing emojis & KEKW around 140s-155s
    for i in range(45):
        msgs.append(
            ChatMessage(
                timestamp=142.0 + (i % 12),
                author=f"viewer_{i}",
                text="😂😂😂 KEKW OMEGALUL bro im dead 💀",
                source="youtube_chat",
            )
        )

    # Hidden find spike around 240s
    for i in range(18):
        msgs.append(
            ChatMessage(
                timestamp=240.0 + (i % 8),
                author=f"finder_{i}",
                text="WAIT LOOK BEHIND THE WALL HIDDEN EASTER EGG 👀🔥",
                source="twitch_chat",
            )
        )

    timeline, highlights, stats = detect_highlights(
        duration=300.0,
        chat_messages=msgs,
        transcript=[],
        max_clip_duration=58.0,
        max_highlights=5,
    )

    assert len(highlights) >= 2
    assert stats["total_chat_messages"] == len(msgs)
    top = highlights[0]
    assert top.start <= 145.0 <= top.end
    assert top.category == "funny"
    assert top.duration <= 58.0

    cats = {h.category for h in highlights}
    assert "hidden" in cats or "new_find" in cats


def test_non_livestream_transcript_and_audio_only():
    transcript = [
        TranscriptSegment(start=5.0, end=12.0, text="Welcome back everyone, today we are exploring the map."),
        TranscriptSegment(start=45.0, end=52.0, text="Wait what?! No way! Look closely behind that wall, there is a hidden secret room!"),
        TranscriptSegment(start=110.0, end=118.0, text="And now let us walk down the normal road."),
    ]
    audio_bins = [(float(t), 0.04 if not (46 <= t <= 53) else 0.78) for t in range(130)]

    _, highlights, stats = detect_highlights(
        duration=130.0,
        chat_messages=[],
        transcript=transcript,
        audio_rms_bins=audio_bins,
        max_clip_duration=58.0,
        max_highlights=4,
    )

    assert stats["has_audio_analysis"] is True
    assert len(highlights) >= 1
    best = highlights[0]
    assert best.start <= 50.0 <= best.end
    assert best.category in ("hidden", "new_find")
    assert best.duration <= 58.0
