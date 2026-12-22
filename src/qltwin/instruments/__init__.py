"""仪器抽象层：SCPI 指令表 + 传输后端（mock / 回放 / PyVISA）+ 高层封装。"""
from . import scpi
from .rack import InstrumentError, InterlockActive, ReadoutRack
from .transport import (
    InterlockActive as TransportInterlockActive,
    MockPlant,
    MockTransport,
    PyVisaTransport,
    RecordingTransport,
    ReplayTransport,
    Transport,
    TransportError,
    make_mock_transport,
)

__all__ = [
    "scpi", "ReadoutRack", "InstrumentError", "InterlockActive",
    "Transport", "TransportError", "MockPlant", "MockTransport", "PyVisaTransport",
    "RecordingTransport", "ReplayTransport", "make_mock_transport",
]
