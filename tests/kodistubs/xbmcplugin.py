from kodistate import state

(SORT_METHOD_NONE, SORT_METHOD_LABEL, SORT_METHOD_LABEL_IGNORE_THE, SORT_METHOD_DATE,
 SORT_METHOD_UNSORTED, SORT_METHOD_VIDEO_YEAR, SORT_METHOD_VIDEO_RATING, SORT_METHOD_DATEADDED,
 SORT_METHOD_EPISODE) = range(9)


def addDirectoryItems(handle, items, totalItems=0):
    assert handle >= 0, "listing with an invalid handle"
    state.items.extend(items)
    return True


def endOfDirectory(handle, succeeded=True, updateListing=False, cacheToDisc=True):
    state.ended.append(succeeded)


def setResolvedUrl(handle, succeeded, listitem):
    state.resolved.append((succeeded, listitem))


def setContent(handle, content):
    state.content = content


def addSortMethod(handle, sortMethod, labelMask="", label2Mask=""):
    pass
