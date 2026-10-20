"""Fake xbmc: records builtins and JSON-RPC payloads, answers conditions from the shared state, never sleeps."""

from fakestate import STATE

LOGDEBUG, LOGINFO, LOGWARNING, LOGERROR, LOGFATAL = 0, 1, 2, 3, 4


def executebuiltin(function, wait=False):
    STATE.run_builtin(function)


def executeJSONRPC(jsonrpccommand):
    return STATE.rpc(jsonrpccommand)


def getCondVisibility(condition):
    return STATE.condition(condition)


def getSkinDir():
    return STATE.skin


def getInfoLabel(infotag):
    return ""


def log(msg, level=LOGDEBUG):
    STATE.logs.append(str(msg))


def sleep(timemillis):
    STATE.wait(timemillis / 1000.0)


class Monitor:
    def abortRequested(self):
        return STATE.abort_requested

    def waitForAbort(self, timeout=0):
        return STATE.wait(timeout)
