"""The KiCad link (`emsolver link`): its own process, JSON-RPC on stdio, talking to a running KiCad 10.

port.py is the interface, kipy_port.py the only module that imports kicad-python (lazily), server.py the protocol,
link state and the poller. The engine never imports any of it.
"""
