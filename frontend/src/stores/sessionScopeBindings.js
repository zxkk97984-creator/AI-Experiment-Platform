// Imported once by the application entry. Each context module registers its
// own resetter; these imports make sure every role is ready before login/logout.
import './teacherContext.js'
import './studentContext.js'
import './adminContext.js'
import '../composables/useLeaveGuard.js'
