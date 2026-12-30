from pydantic import BaseModel, ConfigDict, Field
from typing import Optional
from enum import Enum

from app.searchable import LONGEST_QUERY


class EntityType(str, Enum):
    company = "company"
    brand = "brand"
    holding = "holding"
    government = "government"
    foundation = "foundation"
    fund = "fund"
    nonprofit = "nonprofit"
    person = "person"
    # A 13D filing group is NOT an entity type: it is its own vertex type,
    # `VotingGroup` (2026-10-26), whose API `type` reads `voting_group`.


class EntityCreate(BaseModel):
    name: str = Field(max_length=LONGEST_QUERY)
    type: EntityType
    country: Optional[str] = None
    founded: Optional[int] = None
    revenue: Optional[float] = None
    revenue_currency: Optional[str] = Field(default=None, pattern=r"^[A-Z]{3}$")   # ISO 4217
    revenue_as_of: Optional[int] = None                                            # the year
    description: Optional[str] = None


class EntityResponse(EntityCreate):
    id: str
    name: str                # as it is stored, however long

    model_config = ConfigDict(from_attributes=True)
