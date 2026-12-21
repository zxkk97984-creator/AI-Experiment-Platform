import {
  cancelPendingLeave,
  clearDraftSources,
  discardAndLeave,
  hasDirtyDrafts,
  installLeaveGuard,
  isNavigationApproved,
  registerDraftSource,
  requestNavigation,
  saveDirtyAndLeave,
  useLeaveGuard,
} from './useLeaveGuard.js'

export {
  registerDraftSource,
  clearDraftSources,
  cancelPendingLeave,
  discardAndLeave,
  saveDirtyAndLeave,
  hasDirtyDrafts,
  isNavigationApproved,
  installLeaveGuard,
}

export const requestTeacherNavigation = requestNavigation

export function useTeacherLeaveGuard() {
  const guard = useLeaveGuard()
  return {
    state: guard.state,
    requestNavigation: requestTeacherNavigation,
    cancelPendingLeave: guard.cancelPendingLeave,
    discardAndLeave: guard.discardAndLeave,
    saveDirtyAndLeave: guard.saveDirtyAndLeave,
    canSavePending: guard.canSavePending,
  }
}
