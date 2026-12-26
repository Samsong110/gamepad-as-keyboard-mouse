"""voice_local - 绕开输入法的本地语音转文字

为什么需要它：微信输入法（以及任何走 Windows 输入法框架的方案）只在
「接受输入法上下文」的窗口里工作。部分指纹浏览器、沙盒程序会让输入法
整个失效，表现是按下语音键完全没反应。这条链路不碰输入法，自己录音、
自己识别、把文字当键盘输入直接打进去，所以任何接受键盘的窗口都能用。

依赖（系统 Python310 自带）：sounddevice / numpy / faster-whisper
可选：zhconv（繁→简词级转换，装了就有，没装会自动退回 Windows 自带逐字转换）

**中文为什么老是出繁体**：whisper 的语料里中文以繁体为主，`language="zh"`
只说了「这是中文」，没说「要简体」，所以它按语料习惯往繁体输出。
两道闸一起上才稳：
1. `initial_prompt` 里明确写「简体中文」——这是给模型的上下文提示，能明显压低繁体倾向；
2. 出字后再做一次繁转简兜底——模型偶尔还是会漏，这一步是确定性的。
"""

import ctypes
import gc
import threading
import time

import numpy as np
import sounddevice as sd

TARGET_SR = 16000
SILENCE_RMS = 0.004  # 低于这个电平就当没说（避免识别出幻觉文字）

# 给模型的上下文提示。不只是压繁体，还能顺手把标点带出来（不加的话经常一整段没有标点）。
DEFAULT_PROMPT = "以下是普通话的句子，简体中文，带标点符号。"

# ---------------- 繁 → 简 ----------------
# zhconv 是词级转换表（MediaWiki 那套），"怎麼" -> "怎么"、"記憶體" -> "内存" 都对，
# 而且实测 0.018 ms/次，基本不要钱。
# 没装 zhconv 时退回 Windows 自带的 LCMapStringEx(LCMAP_SIMPLIFIED_CHINESE)：
# 它是逐字映射，"怎麼" 会变成 "怎麽"（字对了但词不对），质量差一档，
# 但至少能保证不出繁体，且零依赖。
_zhconv = None
_zhconv_tried = False
_LCMAP_SIMPLIFIED_CHINESE = 0x02000000


def _get_zhconv():
    global _zhconv, _zhconv_tried
    if not _zhconv_tried:
        _zhconv_tried = True
        try:
            import zhconv as _z
            _zhconv = _z
        except Exception:
            _zhconv = None
    return _zhconv


def _lcmap_simplified(text):
    try:
        k = ctypes.WinDLL("kernel32")
        k.LCMapStringEx.restype = ctypes.c_int
        k.LCMapStringEx.argtypes = [
            ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_int,
            ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_ssize_t]
        buf = ctypes.create_unicode_buffer(len(text) * 2 + 8)
        n = k.LCMapStringEx("zh-CN", _LCMAP_SIMPLIFIED_CHINESE, text, len(text),
                            buf, len(buf), None, None, 0)
        return buf.value if n > 0 else text
    except Exception:
        return text


def to_simplified(text):
    """把识别结果统一成简体。已经是简体时原样返回。"""
    if not text:
        return text
    z = _get_zhconv()
    if z is not None:
        try:
            return z.convert(text, "zh-cn")
        except Exception:
            pass
    return _lcmap_simplified(text)


def find_input_device(keyword):
    """按名字关键词找麦克风；找不到返回 None（= 用系统默认）。"""
    if not keyword:
        return None
    kw = keyword.lower()
    hosts = sd.query_hostapis()
    best = None
    for idx, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] <= 0:
            continue
        name = dev["name"].lower()
        if kw not in name:
            continue
        # 优先 WASAPI（延迟低、能共享），其次是 MME
        api = hosts[dev["hostapi"]]["name"].lower()
        rank = 0 if "wasapi" in api else (1 if "mme" in api else 2)
        if best is None or rank < best[0]:
            best = (rank, idx, dev["name"])
    if best:
        return best[1], best[2]
    return None


class LocalVoice:
    def __init__(self, mic_keyword="dji mic", model_path=None, language="zh",
                 max_seconds=60.0, log=None, prompt=None, simplify=True,
                 beam_size=3):
        self.mic_keyword = mic_keyword
        self.model_path = model_path
        self.language = language
        self.max_seconds = max_seconds
        self.log = log or (lambda *a: None)
        # 空字符串 = 显式关闭提示词；None = 用默认的「简体中文」提示
        self.prompt = DEFAULT_PROMPT if prompt is None else str(prompt)
        self.simplify = bool(simplify)
        # beam_size=1 是贪心解码，最快但最容易读错/出繁体；3 是速度与准确率的折中
        self.beam_size = max(1, int(beam_size))
        self._model = None
        self._ready = threading.Event()
        self._load_error = None
        self._stream = None
        self._chunks = []
        self._frames = 0
        self._sr = TARGET_SR
        self._lock = threading.Lock()
        self._loading_started = False

    # ---------- 模型 ----------
    def warmup(self):
        """后台加载模型。首次加载约 2~3 秒，别让用户按下去才等。"""
        with self._lock:
            if self._loading_started:
                return
            self._loading_started = True
        threading.Thread(target=self._load_model, daemon=True).start()

    def _load_model(self):
        try:
            t0 = time.time()
            from faster_whisper import WhisperModel
            self._model = WhisperModel(self.model_path, device="cpu",
                                       compute_type="int8", cpu_threads=6)
            self._ready.set()
            self.log("语音模型已就绪（%.1f 秒）" % (time.time() - t0))
        except Exception as e:
            self._load_error = e
            self._ready.set()
            self.log("语音模型加载失败: %s: %s" % (type(e).__name__, e))

    @property
    def ready(self):
        return self._ready.is_set() and self._model is not None

    # ---------- 录音 ----------
    def _open_stream(self, device, channels):
        """先试 16k 单声道；失败退回设备默认采样率。"""
        attempts = [(TARGET_SR, channels)]
        try:
            info = sd.query_devices(device if device is not None else sd.default.device[0])
            attempts.append((int(info["default_samplerate"]), channels))
        except Exception:
            pass
        last = None
        for sr, ch in attempts:
            try:
                st = sd.InputStream(device=device, channels=ch, samplerate=sr,
                                    dtype="float32", blocksize=0, callback=self._cb)
                st.start()
                self._sr = sr
                return st
            except Exception as e:
                last = e
        raise last

    def _cb(self, indata, frames, time_info, status):
        if self._frames >= self.max_seconds * self._sr:
            return
        self._chunks.append(indata[:, 0].copy())
        self._frames += frames

    def start(self):
        """开始录音。返回 (ok, 说明)。"""
        if self._stream is not None:
            return False, "已经在录了"
        found = find_input_device(self.mic_keyword)
        if found:
            device, dev_name = found
        else:
            device, dev_name = None, "系统默认"
            self.log("没找到名字含 %r 的麦克风，改用系统默认" % self.mic_keyword)
        with self._lock:
            self._chunks = []
            self._frames = 0
        try:
            self._stream = self._open_stream(device, 1)
        except Exception as e:
            self._stream = None
            return False, "打不开麦克风 %s: %s" % (dev_name, e)
        self.log("录音开始（%s, %d Hz）" % (dev_name, self._sr))
        return True, dev_name

    def stop_async(self, on_text):
        """停止录音，后台识别，识别完调用 on_text(text)。"""
        st = self._stream
        if st is None:
            return
        self._stream = None
        try:
            st.stop()
            st.close()
        except Exception:
            pass
        chunks = self._chunks
        self._chunks = []
        dur = self._frames / float(self._sr or TARGET_SR)
        self._frames = 0
        threading.Thread(target=self._worker, args=(chunks, dur, on_text),
                         daemon=True).start()

    # ---------- 识别 ----------
    def _transcribe(self, audio):
        """跑一次识别，返回纯文本。单独抽出来是为了失败后能原样重试一次。"""
        segs, _info = self._model.transcribe(
            audio, language=self.language, beam_size=self.beam_size,
            vad_filter=True, condition_on_previous_text=False,
            initial_prompt=self.prompt or None)
        return "".join(s.text for s in segs).strip()

    def _worker(self, chunks, dur, on_text):
        if not chunks:
            on_text("")
            return
        audio = np.concatenate(chunks).astype(np.float32)
        rms = float(np.sqrt(np.mean(audio ** 2)))
        if rms < SILENCE_RMS:
            self.log("没听到声音（RMS %.4f），跳过识别" % rms)
            on_text("")
            return

        if not self._ready.is_set():
            self.log("模型还在加载，等它……")
            self._ready.wait(timeout=60)
        if self._model is None:
            self.log("模型不可用：%s" % self._load_error)
            on_text("")
            return

        # 重采样到 16k（whisper 只吃 16k）
        if self._sr != TARGET_SR:
            n = int(round(len(audio) * TARGET_SR / float(self._sr)))
            if n > 1:
                src = np.linspace(0, len(audio) - 1, n)
                audio = np.interp(src, np.arange(len(audio)), audio).astype(np.float32)

        t0 = time.time()
        try:
            text = self._transcribe(audio)
        except Exception as e:
            # 「mkl_malloc: failed to allocate memory」不是内存不够（实测那时还空着
            # 12 GB），是 ctranslate2 开 6 个线程同时要大块时撞上了瞬时峰值/碎片。
            # 隔一下、GC 一次再试，实测能过。别让用户按完 A 一个字都没出。
            if "alloc" in str(e).lower() or "mkl" in str(e).lower():
                gc.collect()
                time.sleep(0.4)
                try:
                    text = self._transcribe(audio)
                except Exception as e2:
                    self.log("识别出错（重试仍失败）: %s: %s" % (type(e2).__name__, e2))
                    on_text("")
                    return
            else:
                self.log("识别出错: %s: %s" % (type(e).__name__, e))
                on_text("")
                return

        raw = text
        if self.simplify:
            text = to_simplified(text)
            if text != raw:
                self.log("繁转简：%s -> %s" % (raw, text))
        self.log("识别完成：%.1f 秒音频 -> %.1f 秒，%d 字"
                 % (dur, time.time() - t0, len(text)))
        on_text(text)
