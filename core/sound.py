"""Hearing the computer: how loud it is, and finding a recorded sound again.

* OutputMeter: the peak level of what the speakers play right now (0..1). Uses Windows'
  own audio meter (Core Audio) through ctypes: no extra library, almost no CPU.
* MicMeter, record_clip, Listener: need the small "soundcard" library
  (pip install soundcard), because they read the sound itself.
* features / similarity: a sound's "fingerprint" (how its loudness is spread over the
  pitches, frame by frame), compared with what plays now. Only NumPy.
"""
from __future__ import annotations

import sys
import threading
import time

IS_WINDOWS = sys.platform == "win32"
NEEDS_SOUNDCARD = "This needs one more library. Install it with:  pip install soundcard"
RATE = 32000
FRAME = 1024          # samples per fingerprint frame (32 ms)
BANDS = 24


class SoundError(RuntimeError):
    pass


# ============================================================================ the output meter (Windows)
class OutputMeter:
    """Peak level of the default speakers, 0..1 (Windows' IAudioMeterInformation)."""

    def __init__(self):
        if not IS_WINDOWS:
            raise SoundError("Listening to the computer's sound works on Windows only.")
        import ctypes
        import uuid
        from ctypes import wintypes
        self._ct = ctypes

        class GUID(ctypes.Structure):
            _fields_ = [("data", ctypes.c_ubyte * 16)]

        def guid(text):
            g = GUID()
            ctypes.memmove(g.data, uuid.UUID(text).bytes_le, 16)
            return g

        self._guid = guid
        ole = ctypes.OleDLL("ole32")
        try:
            ole.CoInitializeEx(None, 0)        # this thread (the detector's) talks to COM
        except OSError:
            pass                               # it already does
        self._enum = ctypes.c_void_p()
        try:
            ole.CoCreateInstance(ctypes.byref(guid("BCDE0395-E52F-467C-8E3D-C4579291692E")), None, 1,
                                 ctypes.byref(guid("A95664D2-9614-4F35-A746-DE8DB63617E6")), ctypes.byref(self._enum))
        except OSError as exc:
            raise SoundError(f"Windows' sound system did not answer ({exc}).") from None
        self._HRESULT = wintypes.LONG
        self._meter = None
        self._opened = 0.0
        self._open()

    def _method(self, obj, index, *argtypes):
        ct = self._ct
        vtbl = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
        return ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *argtypes)(vtbl[index])

    def _release(self, obj) -> None:
        if obj:
            try:
                self._method(obj, 2)(obj)
            except Exception:
                pass

    def _open(self) -> None:
        """The meter of the default speakers (again every few seconds: they may change)."""
        ct = self._ct
        self._release(self._meter)
        self._meter = None
        dev = ct.c_void_p()
        # IMMDeviceEnumerator::GetDefaultAudioEndpoint(eRender, eMultimedia, &device)
        hr = self._method(self._enum, 4, ct.c_int, ct.c_int, ct.POINTER(ct.c_void_p))(self._enum, 0, 1, ct.byref(dev))
        if hr != 0 or not dev:
            raise SoundError("No speakers found.")
        meter = ct.c_void_p()
        iid = self._guid("C02216F6-8C67-4B5B-9D00-D008E73E0064")
        # IMMDevice::Activate(IID_IAudioMeterInformation, CLSCTX_ALL, NULL, &meter)
        hr = self._method(dev, 3, ct.c_void_p, ct.c_ulong, ct.c_void_p, ct.POINTER(ct.c_void_p))(
            dev, ct.byref(iid), 0x17, None, ct.byref(meter))
        self._release(dev)
        if hr != 0 or not meter:
            raise SoundError("The speakers' level cannot be read.")
        self._meter = meter
        self._opened = time.perf_counter()

    def peak(self) -> float:
        ct = self._ct
        if time.perf_counter() - self._opened > 5:
            try:
                self._open()
            except SoundError:
                return 0.0
        value = ct.c_float()
        hr = self._method(self._meter, 3, ct.POINTER(ct.c_float))(self._meter, ct.byref(value))
        return float(value.value) if hr == 0 else 0.0

    def close(self) -> None:
        self._release(self._meter)
        self._release(self._enum)
        self._meter = self._enum = None


# ============================================================================ with "soundcard"
def _com_init() -> None:
    """Windows' sound system (COM) must be set up on every thread that uses it."""
    if IS_WINDOWS:
        import ctypes
        try:
            ctypes.OleDLL("ole32").CoInitializeEx(None, 0)
        except OSError:
            pass                               # already set up (in another mode): fine


_loading = threading.Lock()


def _soundcard():
    """The "soundcard" library, ready for this thread. Raises SoundError."""
    sc = sys.modules.get("soundcard")
    if sc is None or not hasattr(sc, "default_speaker"):
        sc = _load_soundcard()
    _com_init()
    return sc


def _load_soundcard():
    """Loads the library, on a thread of its own: while it loads, it sets up Windows' sound system
    itself, and when that was done already on its thread it stops with an error. (AutoKit sets it
    up on every thread that hears something, so it said that the library is missing.)"""
    got = {}

    def load():
        try:
            import warnings
            import soundcard
            warnings.filterwarnings("ignore", category=getattr(soundcard, "SoundcardRuntimeWarning", RuntimeWarning))
            com = getattr(sys.modules.get("soundcard.mediafoundation"), "_com", None)
            if com is not None:
                com.com_loaded = False         # (it must not switch the sound system off on another thread at the end)
            got["library"] = soundcard
        except ImportError as exc:
            got["missing"] = exc
        except Exception as exc:
            got["problem"] = exc

    with _loading:
        thread = threading.Thread(target=load, name="load-soundcard", daemon=True)
        thread.start()
        thread.join()
    if "library" in got:
        return got["library"]
    if "missing" in got:
        raise SoundError(NEEDS_SOUNDCARD) from None
    problem = got.get("problem")
    raise SoundError(f"The sound library could not start: {str(problem) or type(problem).__name__}") from None


def _why(what: str, exc) -> str:
    """Windows' error code in words."""
    if isinstance(exc, SoundError):
        return str(exc)
    text = str(exc)
    if "80070490" in text:                     # "element not found"
        return f"Windows has no {what} right now."
    if "80070005" in text and what == "microphone":
        return "Windows does not let this app use the microphone. Allow it in Windows Settings > Privacy & security > Microphone."
    if "88890004" in text:
        return f"The {what} was unplugged or changed."
    return f"The {what} cannot be used: {text or type(exc).__name__}"


def _device(what: str, get):
    try:
        return get()
    except Exception as exc:
        raise SoundError(_why(what, exc)) from None


def _loopback(sc):
    """What the speakers play, as something to record from."""
    speaker = _device("speaker", sc.default_speaker)
    # (by its id: the microphone of a headset can have the same name)
    return _device("speaker", lambda: sc.get_microphone(id=str(speaker.id), include_loopback=True))


def _open(device):
    """Starts to record from a device: one channel, RATE numbers a second, 32-bit floats (Windows
    converts). The library writes that into the format that the device itself names, and it gives
    up when a microphone names another one than it knows: then the format is written here."""
    try:
        return device.recorder(samplerate=RATE, channels=1, blocksize=FRAME)
    except AssertionError:
        import struct
        mf = sys.modules["soundcard.mediafoundation"]

        class Recorder(mf._Recorder):
            def __init__(self, client, loopback):
                self._ptr, self.channelmap, self.samplerate, self._idle_start_time = client, [0], RATE, None
                floats = bytes.fromhex("0300000000001000800000aa00389b71")          # KSDATAFORMAT_SUBTYPE_IEEE_FLOAT
                fmt = mf._ffi.new("BYTE[]", struct.pack("<HHIIHHHHI", 0xFFFE, 1, RATE, RATE * 4, 4, 32, 22, 32, 4) + floats)
                flags = 0x00100000 | 0x80000000 | 0x08000000 | 0x00080000 | (0x00020000 if loopback else 0)   # (like the library)
                mf._com.check_error(client[0][0].lpVtbl.Initialize(
                    client[0], mf._ole32.AUDCLNT_SHAREMODE_SHARED, flags, int(FRAME / RATE * 10_000_000), 0,
                    mf._ffi.cast("WAVEFORMATEXTENSIBLE*", fmt), mf._ffi.NULL))
        return Recorder(device._audio_client(), device.isloopback)


class _Stream:
    """Reads a sound device on its own thread into a short ring of samples. find() gives the
    device that Windows uses right now: when you unplug the headphones, or change to other
    speakers, it goes on with the new one."""
    RETRY_S = 2.0              # after a problem
    LOOK_S = 5.0               # is it still the device that Windows uses?

    def __init__(self, find, seconds: float, on_block=None):
        import numpy as np
        self.np = np
        self.size = int(RATE * seconds)
        self.ring = np.zeros(self.size, np.float32)
        self.pos = 0
        self.total = 0
        self.lock = threading.Lock()
        self.on_block = on_block
        self.error = None          # why nothing comes right now
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(find, find()), name="sound", daemon=True)
        self._thread.start()

    def _run(self, find, device) -> None:
        _com_init()
        while not self._stop.is_set():
            try:
                self._read(find, device or find())
            except Exception as exc:          # the device went away ...
                self.error = exc
                self._stop.wait(self.RETRY_S)
            device = None

    def _read(self, find, device) -> None:
        """Until the end, or until Windows uses another device."""
        np = self.np
        with _open(device) as rec:
            look = time.monotonic() + self.LOOK_S
            while not self._stop.is_set():
                block = np.asarray(rec.record(numframes=FRAME), np.float32).reshape(-1)
                with self.lock:
                    n = len(block)
                    end = self.pos + n
                    if end <= self.size:
                        self.ring[self.pos:end] = block
                    else:
                        k = self.size - self.pos
                        self.ring[self.pos:] = block[:k]
                        self.ring[:n - k] = block[k:]
                    self.pos = end % self.size
                    self.total += n
                self.error = None
                if self.on_block is not None:
                    self.on_block(block)
                if time.monotonic() >= look:
                    look = time.monotonic() + self.LOOK_S
                    if find().id != device.id:
                        return

    def last(self, n: int):
        with self.lock:
            n = min(n, self.size, self.total)
            start = (self.pos - n) % self.size
            if start + n <= self.size:
                return self.ring[start:start + n].copy()
            return self.np.concatenate([self.ring[start:], self.ring[:self.pos]])

    def close(self) -> None:
        self._stop.set()


class MicMeter:
    """Peak level of the microphone, 0..1."""

    def __init__(self):
        sc = _soundcard()
        self._peak = 0.0
        self._stream = _Stream(lambda: _device("microphone", sc.default_microphone), 0.5, self._block)

    def _block(self, block) -> None:
        self._peak = max(self._peak, float(abs(block).max()) if len(block) else 0.0)

    def peak(self) -> float:
        if self._stream.error is not None:
            raise SoundError(_why("microphone", self._stream.error))
        p, self._peak = self._peak, 0.0
        return min(1.0, p)

    def close(self) -> None:
        self._stream.close()


def record_clip(seconds: float):
    """What the speakers play for `seconds` (mono float32 at RATE), with the quiet start and
    end cut off. Raises SoundError. (Windows sends nothing while it is silent, so this reads
    for `seconds` of clock time instead of waiting for a number of samples.)"""
    sc = _soundcard()
    stream = _Stream(lambda: _loopback(sc), seconds + 0.5)
    time.sleep(seconds)
    stream.close()
    if stream.error is not None and stream.total == 0:
        raise SoundError(_why("speaker", stream.error))
    return trim(stream.last(int(RATE * seconds)))


def trim(data):
    import numpy as np
    if not len(data):
        return data
    frames = len(data) // FRAME
    if frames < 2:
        return data
    energy = np.sqrt((data[:frames * FRAME].reshape(frames, FRAME) ** 2).mean(axis=1))
    loud = np.nonzero(energy >= max(energy.max() * 0.08, 1e-4))[0]
    if not len(loud):
        return data[:0]
    return data[loud[0] * FRAME:(loud[-1] + 1) * FRAME]


# ============================================================================ fingerprints (NumPy only)
FLOOR_DB = 25        # in each frame, pitches this much quieter than the loudest one count as silence
_BANDMAP = None


class Fingerprint:
    """A sound's fingerprint: frame by frame (16 ms steps), the SHAPE of its loudness across
    BANDS pitch bands (normalized: the volume does not matter) and how loud the frame is."""

    def __init__(self, shape, energy):
        self.shape = shape          # frames x BANDS, each row normalized
        self.energy = energy        # frames

    def __len__(self):
        return len(self.shape)


def _bandmap(np):
    global _BANDMAP
    if _BANDMAP is None:
        freqs = np.fft.rfftfreq(FRAME, 1 / RATE)
        edges = np.geomspace(120, 9000, BANDS + 1)
        m = np.zeros((len(freqs), BANDS), np.float32)
        for b in range(BANDS):
            m[(freqs >= edges[b]) & (freqs < edges[b + 1]), b] = 1
        _BANDMAP = m
    return _BANDMAP


def features(samples) -> Fingerprint:
    import numpy as np
    samples = np.asarray(samples, np.float32).reshape(-1)
    if len(samples) < FRAME:
        return Fingerprint(np.zeros((0, BANDS), np.float32), np.zeros(0, np.float32))
    hop = FRAME // 2
    n = 1 + (len(samples) - FRAME) // hop
    idx = np.arange(FRAME)[None, :] + hop * np.arange(n)[:, None]
    spec = np.abs(np.fft.rfft(samples[idx] * np.hanning(FRAME).astype(np.float32), axis=1)) ** 2
    bands = spec.astype(np.float32) @ _bandmap(np)
    db = 10 * np.log10(bands + 1e-10)
    db = np.maximum(db, db.max(axis=1, keepdims=True) - FLOOR_DB)        # background hiss → flat
    db -= db.mean(axis=1, keepdims=True)
    db /= np.linalg.norm(db, axis=1, keepdims=True) + 1e-6               # silence → all zeros
    return Fingerprint(db.astype(np.float32), bands.sum(axis=1).astype(np.float32))


def similarity(clip: Fingerprint, live: Fingerprint) -> float:
    """0..1: how well the clip matches somewhere in the live sound (at its best place). The
    clip's loud frames count more than its quiet ones; the volume itself does not matter."""
    import numpy as np
    n, m = len(clip), len(live)
    if n == 0 or m < n:
        return 0.0
    total = float(clip.energy.sum())
    if total <= 0:
        return 0.0
    weights = np.sqrt(clip.energy / clip.energy.max())
    weights /= weights.sum()
    # frame-by-frame match of every clip frame with every live frame, then each start place
    dots = clip.shape @ live.shape.T                                     # n x m
    loud = np.concatenate([[0.0], np.cumsum(live.energy, dtype=np.float64)])
    best = 0.0
    rows = np.arange(n)
    for off in range(0, m - n + 1):
        if loud[off + n] - loud[off] < total * 0.01:                     # 20 dB quieter: not it
            continue
        best = max(best, float((dots[rows, rows + off] * weights).sum()))
    return max(0.0, min(1.0, best))


class Listener:
    """Listens to the speakers and says how much the recorded clip sounded like what played
    since the last question."""

    def __init__(self, clip):
        import numpy as np
        self.np = np
        sc = _soundcard()
        self.clip_f = features(clip)
        if len(self.clip_f) < 2:
            raise SoundError("The recorded sound is too short.")
        self.window = len(clip) + RATE // 2
        self._stream = _Stream(lambda: _loopback(sc), max(1.0, self.window / RATE + 0.5))
        self._seen = 0

    def best_since_last(self) -> float:
        if self._stream.error is not None:
            raise SoundError(_why("speaker", self._stream.error))
        total = self._stream.total
        if total - self._seen < FRAME:
            return 0.0
        self._seen = total
        live = self._stream.last(self.window)
        return similarity(self.clip_f, features(live))

    def close(self) -> None:
        self._stream.close()
