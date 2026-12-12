from apps.accounts.management.account import AccountCommand


class Command(AccountCommand):
    label = "Superuser"
    help = "Create a Django superuser without a dashboard role."

    def save_user(self, user):
        user.is_staff = True
        user.is_superuser = True
        user.save(force_insert=True)
        return user
