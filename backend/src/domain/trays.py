"""Input models for limit-selected tray runs.

A trial batch carries trays as weighed, not the limits: the limit for each
tray is selected from the published catalogue by cultivar and weighing time.
"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator


Code = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9-]{0,19}$")]
Cultivar = Annotated[str, Field(min_length=1, max_length=40)]


class TrayLine(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    code: Code
    cultivar: Cultivar
    weighed_at_ms: int = Field(ge=0, le=9_000_000_000_000)
    in_grams: int = Field(ge=1, le=2_000_000)
    out_grams: int = Field(ge=0, le=2_000_000)

    @model_validator(mode="after")
    def out_not_heavier_than_in(self):
        if self.out_grams > self.in_grams:
            raise ValueError("出秤重量不能高于入秤重量")
        return self


class TrayPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    trays: list[TrayLine] = Field(min_length=1, max_length=150)

    @model_validator(mode="after")
    def unique_codes(self):
        codes = [tray.code for tray in self.trays]
        if len(set(codes)) != len(codes):
            raise ValueError("每个托盘编号必须唯一")
        return self


class Segment(BaseModel):
    """One effective limit window in a publication."""

    model_config = ConfigDict(extra="forbid", strict=True)

    cultivar: Cultivar
    start_ms: int = Field(ge=0, le=9_000_000_000_000)
    end_ms: int | None = Field(default=None, ge=0, le=9_000_000_000_000)
    minimum_loss_per_mille: int = Field(ge=0, le=999)
    maximum_loss_per_mille: int = Field(ge=1, le=1000)

    @model_validator(mode="after")
    def ordered_window(self):
        if self.end_ms is not None and self.end_ms <= self.start_ms:
            raise ValueError("生效结束必须晚于生效开始")
        if self.minimum_loss_per_mille > self.maximum_loss_per_mille:
            raise ValueError("失水上限必须不低于下限")
        return self


class Publication(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    label: str = Field(min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=200)
    # Catalogue to amend. Omitted means the latest published version.
    base_seq: int | None = Field(default=None, ge=1)
    segments: list[Segment] = Field(min_length=1, max_length=200)
