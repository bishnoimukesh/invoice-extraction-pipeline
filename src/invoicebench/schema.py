"""The header fields we extract. One definition serves the model, the labels and the scoring."""

from pydantic import BaseModel, ConfigDict, Field

FIELD_KINDS = {
    "invoice_number": "id",
    "issue_date": "date",
    "due_date": "date",
    "vendor_name": "text",
    "buyer_name": "text",
    "currency": "currency",
    "subtotal": "money",
    "tax": "money",
    "total": "money",
}


class ExtractedField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str | None = Field(description="Normalised value, or null if not printed on the invoice")
    quote: str | None = Field(
        description="Exact text on the page the value came from, or null if there is none"
    )


class InvoiceHeader(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invoice_number: ExtractedField
    issue_date: ExtractedField
    due_date: ExtractedField
    vendor_name: ExtractedField
    buyer_name: ExtractedField
    currency: ExtractedField
    subtotal: ExtractedField
    tax: ExtractedField
    total: ExtractedField

    def values(self) -> dict[str, str | None]:
        return {name: getattr(self, name).value for name in FIELD_KINDS}
