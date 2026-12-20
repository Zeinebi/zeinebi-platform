"""Keep the estimated months of undated payments in step with the payments and the schedule."""
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from .models import Installment, Payment


@receiver(pre_save, sender=Payment)
def _remember_owner(sender, instance, **kw):
    instance._old_owner = None
    if instance.pk:
        old = Payment.all_objects.filter(pk=instance.pk).values_list("member_id", "year").first()
        instance._old_owner = old


@receiver(post_save, sender=Payment)
@receiver(post_delete, sender=Payment)
def _payment_changed(sender, instance, **kw):
    if kw.get("raw"):
        return
    from .subscriptions import rebuild_allocations
    rebuild_allocations(instance.member_id, instance.year)
    old = getattr(instance, "_old_owner", None)
    if old and old != (instance.member_id, instance.year):
        rebuild_allocations(*old)


@receiver(post_save, sender=Installment)
@receiver(post_delete, sender=Installment)
def _schedule_changed(sender, instance, **kw):
    if kw.get("raw"):
        return
    from .models import SubscriptionYear
    from .subscriptions import rebuild_all_allocations
    plan = SubscriptionYear.objects.filter(pk=instance.plan_id).first()
    if plan is not None:  # (the whole schedule may be being deleted)
        rebuild_all_allocations(plan.year)
