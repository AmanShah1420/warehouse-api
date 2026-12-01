"""Explicit, destructive: removes ONLY demo pallets (DEMO- prefix) and their movements, then re-seeds."""
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from warehouse.models import Movement, Pallet
from warehouse.management.commands.seed_demo import DEMO_PREFIX


class Command(BaseCommand):
    help = "Delete demo pallets/movements and re-seed. Requires --confirm-db <exact database name>."

    def add_arguments(self, parser):
        parser.add_argument("--confirm-db", required=True, help="Must equal the active database name/path.")

    def handle(self, *args, **opts):
        active = str(connection.settings_dict["NAME"])
        if opts["confirm_db"] != active:
            raise CommandError(f"--confirm-db does not match the active database ({active}). Nothing deleted.")
        pallets = Pallet.objects.filter(pallet_number__startswith=DEMO_PREFIX)
        Movement.objects.filter(pallet__in=pallets).delete()
        deleted, _ = pallets.delete()
        self.stdout.write(f"Deleted {deleted} demo pallet rows.")
        call_command("seed_demo", stdout=self.stdout)
