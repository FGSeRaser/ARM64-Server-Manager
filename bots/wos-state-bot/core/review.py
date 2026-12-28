"""Check-before-save dialog for OCR results: save, correct by hand or discard."""
import discord

from . import ocr
from .i18n import T, use_user
from .util import embed, fmt_num, table, WARN, GOOD


def review_embed(title: str, rows, hint: str = "", matcher=None) -> discord.Embed:
    """rows = [{'name', 'value'}]; matcher(name) -> member row or None (marks unknown names)."""
    lines = []
    unknown = 0
    for i, row in enumerate(rows[:40], start=1):
        mark = ""
        if matcher is not None:
            member = matcher(row["name"])
            mark = "✓" if member else "?"
            if not member:
                unknown += 1
        lines.append((f"{i}.", mark, row["name"], fmt_num(row["value"])))
    body = table(lines, [3, 1, 22, 15], ["<", "<", "<", ">"]) if lines else T("*Nichts erkannt.*", "*Nothing recognised.*")
    if len(rows) > 40:
        body += T(f"\n… und {len(rows) - 40} weitere", f"\n… and {len(rows) - 40} more")
    text = (hint + "\n\n" if hint else "") + body
    if matcher is not None and rows:
        text += T(f"\n✓ = Mitglied erkannt · ? = unbekannter Name ({unknown})", f"\n✓ = member recognised · ? = unknown name ({unknown})")
    text += T("\n\n**Bitte prüfen!** Texterkennung ist nie ganz fehlerfrei – mit ✏️ kannst du alles korrigieren.", "\n\n**Please check!** Text recognition is never perfect – use ✏️ to correct anything.")
    return embed(title, text[:4000], WARN)


class CorrectModal(discord.ui.Modal):
    def __init__(self, view: "ReviewView"):
        super().__init__(title=T("Ergebnis korrigieren", "Correct the result"))
        self.review = view
        text = ocr.rows_to_text(view.rows)
        self.box = discord.ui.TextInput(
            label=T("Eine Zeile pro Eintrag:  Name ; Zahl", "One line per entry:  Name ; Number"),
            style=discord.TextStyle.paragraph, default=text[:3900], max_length=4000, required=False)
        self.add_item(self.box)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        self.review.rows = ocr.text_to_rows(self.box.value)
        await interaction.response.edit_message(
            embed=review_embed(self.review.title, self.review.rows, self.review.hint, self.review.matcher), view=self.review)


class ReviewView(discord.ui.View):
    """on_save(interaction, rows) does the actual saving and answers the interaction."""

    def __init__(self, author_id: int, title: str, rows, on_save, hint: str = "", matcher=None):
        super().__init__(timeout=1800)
        self.author_id = author_id
        self.title = title
        self.rows = rows
        self.on_save = on_save
        self.hint = hint
        self.matcher = matcher
        self.save.label = T("Speichern", "Save")
        self.correct.label = T("Korrigieren", "Correct")
        self.discard.label = T("Verwerfen", "Discard")

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        use_user(interaction)
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(T("Nur wer den Import gestartet hat, kann ihn speichern.",
                                                      "Only the person who started the import can save it."), ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Speichern", style=discord.ButtonStyle.success, emoji="✅")
    async def save(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.rows:
            await interaction.response.send_message(T("Es gibt nichts zu speichern.", "There is nothing to save."), ephemeral=True)
            return
        self.stop()
        await self.on_save(interaction, self.rows)

    @discord.ui.button(label="Korrigieren", style=discord.ButtonStyle.secondary, emoji="✏️")
    async def correct(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(CorrectModal(self))

    @discord.ui.button(label="Verwerfen", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def discard(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(embed=embed(self.title, T("Verworfen – nichts gespeichert.", "Discarded – nothing saved.")), view=None)


async def read_attachments(attachments) -> tuple:
    """Reads one or more screenshots and merges the rows. Returns (rows, raw_text)."""
    rows, texts = [], []
    for attachment in attachments:
        if attachment is None:
            continue
        if not (attachment.content_type or "").startswith("image/"):
            continue
        data = await attachment.read()
        text = await ocr.read_image(data)
        texts.append(text)
        for row in ocr.parse_rows(text):
            if not any(r["name"].lower() == row["name"].lower() for r in rows):
                rows.append(row)
    return rows, "\n".join(texts)


def done_embed(title: str, text: str) -> discord.Embed:
    return embed(title, text, GOOD)
