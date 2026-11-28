# Round 8: delete flow, and update versus delete

Sent by the participant on 28 November 2026 in the design interview ([D10](DECISIONS.md)): an image, then the text below. The text is copied without corrections. The image was drawn with Miro AI and was later removed from the repo at the participant's request. A new one is to follow.

---

> for delete
>
> * Update: it never deletes. It closes the old fact's time window and adds the new fact, so the old value stays as history. A "from next week" change keeps the old value current until the start date.
> * Delete: it removes a fact only when that fact has no source left. That is why the dentist's Friday time survives when the calendar update still supports it.
