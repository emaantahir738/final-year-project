from django.db.backends.signals import connection_created
from django.dispatch import receiver


@receiver(connection_created)
def configure_sqlite_connection(sender, connection, **kwargs):
    if connection.vendor != "sqlite":
        return
    name = str(connection.settings_dict["NAME"])
    if name != ":memory:" and "mode=memory" not in name:
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA busy_timeout = 20000")
            cursor.execute("PRAGMA journal_mode = WAL")
