"""Bureau posts as roles, and give the three bureau members theirs."""
from django.db import migrations

POSTS = {"medfall": "مسؤول الثقافة", "khalid": "مسؤول التنظيم", "medyeslem": "مسؤول العلاقات الخارجية"}


def forward(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("auth", "User")
    member, _ = Group.objects.get_or_create(name="عضو")
    for username, post in POSTS.items():
        g, _ = Group.objects.get_or_create(name=post)
        u = User.objects.filter(username=username).first()
        if u:
            u.groups.add(g, member)


def backward(apps, schema_editor):
    apps.get_model("auth", "Group").objects.filter(name__in=POSTS.values()).delete()


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial"), ("auth", "0012_alter_user_first_name_max_length")]
    operations = [migrations.RunPython(forward, backward)]
