from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.connectors.models import DataSource
from apps.connectors.services import sync_live_source


class Command(BaseCommand):
    help = "Sync recent commits & PR events from a real GitHub username."

    def add_arguments(self, parser):
        parser.add_argument("username", type=str, help="GitHub username to poll.")
        parser.add_argument("--token", type=str, default="", help="Optional GitHub PAT for private repos/higher limit.")
        parser.add_argument("--user", type=str, default="demo", help="DigiTwin owner username.")

    def handle(self, *args, **options):
        User = get_user_model()
        owner = User.objects.filter(username=options["user"]).first() or User.objects.first()
        if not owner:
            raise CommandError("No DigiTwin user found. Create one first.")

        gh_user = options["username"].strip()
        source, _ = DataSource.objects.get_or_create(
            owner=owner,
            name=f"GitHub ({gh_user})",
            defaults={
                "connector_type": DataSource.ConnectorType.GITHUB,
                "auth_mode": DataSource.AuthMode.API_KEY if options["token"] else DataSource.AuthMode.NONE,
            },
        )
        cfg = source.get_config()
        cfg["username"] = gh_user
        if options["token"]:
            cfg["token"] = options["token"]
            source.auth_mode = DataSource.AuthMode.API_KEY
        source.set_config(cfg)
        source.save()

        run = sync_live_source(source)
        self.stdout.write(
            self.style.SUCCESS(
                f"GitHub sync ({run.status}): created={run.created_count}, "
                f"skipped={run.skipped_count}, errors={run.error_count}"
            )
        )
        if run.error_log:
            self.stdout.write(self.style.WARNING(run.error_log))
