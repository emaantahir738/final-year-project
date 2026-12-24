from django.urls import path

from . import views

app_name = "quizzes"
urlpatterns = [
    path("", views.configure, name="configure"),
    path("availability/", views.availability, name="availability"),
    path("history/", views.history, name="history"),
    path("<int:attempt_id>/", views.attempt, name="attempt"),
    path("<int:attempt_id>/feedback/<int:question_id>/", views.feedback, name="feedback"),
    path("<int:attempt_id>/results/", views.results, name="results"),
]
