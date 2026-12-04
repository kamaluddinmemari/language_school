from django.core.management.base import BaseCommand
from notifications.recurrence import generate_due_tasks


class Command(BaseCommand):
    help = 'Generate due DailyTasks from recurring class-slot session rules.'

    def handle(self, *args, **options):
        count = generate_due_tasks()
        self.stdout.write(self.style.SUCCESS(f'Created {count} recurring DailyTask(s).'))
