from fastapi import APIRouter

from .account_management import router as account_management_router
from .admin_logs import router as admin_logs_router
from .admin_monitoring import router as admin_monitoring_router
from .admin_monitoring import metrics_extra_router
from .admin_alerts import router as admin_alerts_router
from .ai_governance import router as ai_governance_router
from .admin_task_recovery import router as admin_task_recovery_router
from .admin_maintenance import router as admin_maintenance_router
from .ai_grading import router as ai_grading_router
from .academics import router as academics_router
from .announcements import router as announcements_router
from .assignments import router as assignments_router
from .dashboard import router as dashboard_router
from .auth import router as auth_router
from .courses import router as courses_router
from .course_covers import router as course_covers_router
from .environments import router as environments_router
from .exams import router as exams_router
from .experiments import router as experiments_router
from .labs import router as labs_router
from .grading_versions import router as grading_versions_router
from .grading_versions_exam import router as grading_versions_exam_router
from .judge import router as judge_router
from .jupyter import router as jupyter_router
from .lesson_progress import router as lesson_progress_router
from .lesson_videos import router as lesson_videos_router
from .notebooks import router as notebooks_router
from .studio import router as studio_router
from .statistics import router as statistics_router
from .search import router as search_router
from .submissions import router as submissions_router
from .notifications import router as notifications_router
from .appeals import router as appeals_router
from .student_history import router as student_history_router
from .users import router as users_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth_router)
api_router.include_router(academics_router)
api_router.include_router(announcements_router)
api_router.include_router(student_history_router)
api_router.include_router(users_router)
api_router.include_router(courses_router)
api_router.include_router(course_covers_router)
api_router.include_router(environments_router)
api_router.include_router(assignments_router)
api_router.include_router(ai_grading_router)
api_router.include_router(dashboard_router)
api_router.include_router(grading_versions_router)
api_router.include_router(grading_versions_exam_router)
api_router.include_router(judge_router)
api_router.include_router(lesson_progress_router)
api_router.include_router(lesson_videos_router)
api_router.include_router(exams_router)
api_router.include_router(experiments_router)
api_router.include_router(labs_router)
api_router.include_router(jupyter_router)
api_router.include_router(notebooks_router)
api_router.include_router(studio_router)
api_router.include_router(statistics_router)
api_router.include_router(search_router)
api_router.include_router(submissions_router)
api_router.include_router(notifications_router)
api_router.include_router(appeals_router)
api_router.include_router(admin_logs_router)
api_router.include_router(admin_monitoring_router)
api_router.include_router(metrics_extra_router)
api_router.include_router(admin_alerts_router)
api_router.include_router(ai_governance_router)
api_router.include_router(admin_task_recovery_router)
api_router.include_router(admin_maintenance_router)

api_router.include_router(account_management_router)

from .offerings import router as offerings_router
api_router.include_router(offerings_router)

from .course_materials import router as course_materials_router
api_router.include_router(course_materials_router)

from .gradebook import router as gradebook_router
api_router.include_router(gradebook_router)

from .practice import router as practice_router  # noqa: E402
api_router.include_router(practice_router)

from .admin_practice import router as admin_practice_router  # noqa: E402
api_router.include_router(admin_practice_router)

from .practice_social import router as practice_social_router  # noqa: E402
api_router.include_router(practice_social_router)

from .administrative import router as administrative_router  # noqa: E402
api_router.include_router(administrative_router)

from .lab_progression import router as lab_progression_router  # noqa: E402
api_router.include_router(lab_progression_router)

from .lab_notebook_datasets import router as lab_notebook_datasets_router  # noqa: E402
api_router.include_router(lab_notebook_datasets_router)
