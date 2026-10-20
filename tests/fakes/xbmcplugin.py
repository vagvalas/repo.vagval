"""Fake xbmcplugin: every call is recorded in STATE.plugin_calls as (name, args)."""

from fakestate import STATE


def _record(name):
    def call(*args, **kwargs):
        STATE.plugin_calls.append((name, args, kwargs))
        return True

    return call


addDirectoryItem = _record("addDirectoryItem")
addDirectoryItems = _record("addDirectoryItems")
endOfDirectory = _record("endOfDirectory")
setContent = _record("setContent")
setResolvedUrl = _record("setResolvedUrl")
setPluginCategory = _record("setPluginCategory")
