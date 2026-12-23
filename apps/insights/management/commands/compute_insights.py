from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.insights.engine import compute_insights


class Command(BaseCommand):
    help = "Run the statistical correlation & anomaly engine on DailySnapshots."

    def add_arguments(self, parser):
        parser.add_argument("--user", type=str, default="demo", help="Username to analyze.")
        parser.add_argument("--days", type=int, default=0, help="Window size in days (0 = all).")

    def handle(self, *args, **options):
        User = get_user_model()
        owner = User.objects.filter(username=options["user"]).first() or User.objects.first()
        if not owner:
            raise CommandError("No user found. Run 'seed_demo_data' first.")

        days = options["days"] or None
        result = compute_insights(owner, days=days)
        self.stdout.write(
            self.style.SUCCESS(
                f"Insights computed for '{owner.username}': "
                f"created={result['created']}, updated={result['updated']} "
                f"(corr={result['correlations']}, threshold={result['thresholds']}, "
                f"anomalies={result['anomalies']})"
            )
        )
