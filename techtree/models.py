from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils.text import slugify


def make_slug(name: str) -> str:
    return slugify(name.replace("ß", "ss").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue"))[:120] or "x"


class Resource(models.Model):
    """Resource type. Created automatically while parsing because the alpha may add new ones."""

    key = models.SlugField(max_length=50, unique=True)
    name = models.CharField(max_length=50)
    order = models.PositiveSmallIntegerField(default=100)

    class Meta:
        verbose_name = "Ressource"
        verbose_name_plural = "Ressourcen"
        ordering = ["order", "name"]

    def __str__(self):
        return self.name

    # Known names and spellings -> canonical key and sort order
    ALIASES = {
        "eisen": ("eisen", "Eisen", 10),
        "stahl": ("stahl", "Stahl", 20),
        "vv4a": ("vv4a", "VV4A", 30),
        "chemie": ("chemie", "Chemie", 40),
        "chem. elemente": ("chemie", "Chemie", 40),
        "chemische elemente": ("chemie", "Chemie", 40),
        "eis": ("eis", "Eis", 50),
        "wasser": ("wasser", "Wasser", 60),
        "energie": ("energie", "Energie", 70),
        "credits": ("credits", "Credits", 80),
        "bevölkerung": ("bevoelkerung", "Bevölkerung", 90),
        "arbeitskräfte": ("bevoelkerung", "Bevölkerung", 90),
        "einwohner": ("bevoelkerung", "Bevölkerung", 90),
    }

    @classmethod
    def for_name(cls, raw_name: str) -> "Resource":
        normalized = raw_name.strip().lower()
        key, name, order = cls.ALIASES.get(normalized, (make_slug(raw_name)[:50], raw_name.strip()[:50], 100))
        obj, _ = cls.objects.get_or_create(key=key, defaults={"name": name, "order": order})
        return obj


class TechItem(models.Model):
    class Kind(models.TextChoices):
        RESEARCH = "research", "Forschung"
        BUILDING = "building", "Gebäude"
        SHIP = "ship", "Schiff"
        DEFENSE = "defense", "Verteidigung"
        OTHER = "other", "Sonstiges"

    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=120, unique=True)
    kind = models.CharField("Art", max_length=10, choices=Kind.choices, default=Kind.RESEARCH, db_index=True)
    category = models.CharField("Kategorie", max_length=100, blank=True, db_index=True)
    description = models.TextField("Beschreibung", blank=True)
    fp = models.PositiveIntegerField("Forschungspunkte", null=True, blank=True)
    duration = models.CharField("Dauer", max_length=100, blank=True)
    effects = models.JSONField("Wirkung", default=list, blank=True)
    attributes = models.JSONField(
        "Weitere Angaben", default=dict, blank=True, help_text="z. B. evo, max_level, points, workers, levels"
    )
    is_placeholder = models.BooleanField(
        "Platzhalter",
        default=False,
        help_text="Nur als Voraussetzung bekannt, eigene Seite noch nicht eingefügt.",
    )
    source_paste = models.ForeignKey("ingest.Paste", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    first_seen = models.DateTimeField(auto_now_add=True)
    last_confirmed = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Techtree-Eintrag"
        verbose_name_plural = "Techtree"
        ordering = ["kind", "name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("tech_detail", args=[self.slug])

    @classmethod
    def get_or_placeholder(cls, name: str, kind: str | None = None) -> "TechItem":
        slug = make_slug(name)
        item = cls.objects.filter(slug=slug).first()
        if item is None:
            item = cls.objects.create(name=name[:150], slug=slug, kind=kind or cls.Kind.RESEARCH, is_placeholder=True)
        elif item.is_placeholder and kind and item.kind != kind:
            item.kind = kind  # e.g. first seen as an unlock without kind, now known as a building
            item.save(update_fields=["kind"])
        return item


class Cost(models.Model):
    item = models.ForeignKey(TechItem, on_delete=models.CASCADE, related_name="costs")
    resource = models.ForeignKey(Resource, on_delete=models.PROTECT, related_name="+")
    amount = models.BigIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["item", "resource"], name="cost_unique")]
        ordering = ["resource__order"]

    def __str__(self):
        return f"{self.item}: {self.amount} {self.resource}"


class Requirement(models.Model):
    """``item`` requires ``requires``. ``origin`` is the page that stated it: when that page
    is pasted again, exactly its statements are replaced."""

    item = models.ForeignKey(TechItem, on_delete=models.CASCADE, related_name="requirements")
    requires = models.ForeignKey(TechItem, on_delete=models.CASCADE, related_name="unlocks")
    min_level = models.PositiveSmallIntegerField(null=True, blank=True)
    origin = models.ForeignKey(TechItem, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["item", "requires", "origin"], name="requirement_unique")]

    def __str__(self):
        return f"{self.item} braucht {self.requires}"


class TechItemRevision(models.Model):
    """What a pasted text changed on an item (e.g. after a game patch)."""

    item = models.ForeignKey(TechItem, on_delete=models.CASCADE, related_name="revisions")
    paste = models.ForeignKey("ingest.Paste", on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    changes = models.JSONField(default=dict)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.item} ({self.created_at:%d.%m.%Y})"


class OwnedTech(models.Model):
    """What a member has already researched/built (for the path planner)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="owned_tech")
    item = models.ForeignKey(TechItem, on_delete=models.CASCADE, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "item"], name="ownedtech_unique")]

    def __str__(self):
        return f"{self.user}: {self.item}"
