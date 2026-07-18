from pydantic import BaseModel, EmailStr, Field
from .models import AssetType, ProjectStatus


class UserCreate(BaseModel):
    company_name: str
    email: EmailStr
    subscription_tier: str = "starter"


class UserOut(BaseModel):
    id: str
    company_name: str
    email: str
    subscription_tier: str

    class Config:
        from_attributes = True


class BrandKitCreate(BaseModel):
    user_id: str
    name: str = "Default brand"
    primary_color: str = Field(default="#0F766E", pattern=r"^#[0-9A-Fa-f]{6}$")
    secondary_color: str = Field(default="#F59E0B", pattern=r"^#[0-9A-Fa-f]{6}$")
    font_url: str | None = None
    logo_url: str | None = None


class BrandKitOut(BaseModel):
    id: str
    user_id: str
    name: str
    primary_color: str
    secondary_color: str
    font_url: str | None
    logo_url: str | None

    class Config:
        from_attributes = True


class ProjectCreate(BaseModel):
    user_id: str
    brand_kit_id: str
    input_prompt: str = Field(min_length=10)


class AssetOut(BaseModel):
    id: str
    asset_type: AssetType
    s3_url: str

    class Config:
        from_attributes = True


class ProjectOut(BaseModel):
    id: str
    user_id: str
    brand_kit_id: str
    input_prompt: str
    status: ProjectStatus
    error_message: str | None = None
    assets: list[AssetOut] = []

    class Config:
        from_attributes = True


class ProjectQueued(BaseModel):
    project_id: str
    status: ProjectStatus
    message: str
