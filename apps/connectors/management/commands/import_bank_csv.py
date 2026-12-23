from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.connectors.adapters.bank_csv import BankCSVConnector
from apps.connectors.models import DataSource
from apps.connectors.services import ingest_normalized_events


class Command(BaseCommand):
    help = "Idempotently import a bank statement CSV file into DigiTwin."

    def add_arguments(self, parser):
        parser.add_argument("csv_path", type=str, help="Path to the CSV file.")
        parser.add_argument(
            "--user",
            type=str,
            default="",
            help="Username owning the data (defaults to first superuser or demo user).",
        )
        parser.add_argument(
            "--source-name",
            type=str,
            default="Primary Bank CSV",
            help="Name of the DataSource record to attach imported events to.",
        )

    def handle(self, *args, **options):
        csv_file = Path(options["csv_path"])
        if not csv_file.exists():
            raise CommandError(f"CSV file not found: {csv_file}")

        User = get_user_model()
        username = options["user"]
        if username:
            owner = User.objects.filter(username=username).first()
            if not owner:
                raise CommandError(f"User '{username}' does not exist.")
        else:
            owner = User.objects.filter(is_superuser=True).first() or User.objects.first()
            if not owner:
                raise CommandError(
                    "No user found. Run 'python manage.py createsuperuser' or 'seed_demo_data' first."
                )

        source, created = DataSource.objects.get_or_create(
            owner=owner,
            name=options["source_name"],
            defaults={
                "connector_type": DataSource.ConnectorType.BANK_CSV,
                "auth_mode": DataSource.AuthMode.NONE,
            },
        )
        if created:
            source.set_config({"currency": "INR"})
            source.save(update_fields=["encrypted_config"])

        content = csv_file.read_text(encoding="utf-8-sig")
        connector = BankCSVConnector(source)
        events, errors = connector.parse(content)
        run = ingest_normalized_events(source, events, errors)

        self.stdout.write(
            self.style.SUCCESS(
                f"Import complete ({run.status}): "
                f"created={run.created_count}, skipped={run.skipped_count}, errors={run.error_count}"
            )
        )
        if run.error_log:
            self.stdout.write(self.style.WARNING(run.error_log))
