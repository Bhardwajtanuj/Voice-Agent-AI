from gtts import gTTS
import io

def synthesise(text: str, language: str = "en") -> bytes:
    lang_map = {"en": "en", "hi": "hi", "ta": "ta"}
    tts = gTTS(text=text, lang=lang_map.get(language, "en"))
    buf = io.BytesIO()
    tts.write_to_fp(buf)
    return buf.getvalue()