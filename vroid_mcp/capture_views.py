"""Portable regional view names; filenames never contain Windows stream separators."""
from __future__ import annotations

import math
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

REGIONS=('body','face','head','upper','legs','feet')
ANGLES=('front','back','left','right','three_quarter_left','three_quarter_right')
REGIONAL_VIEWS=tuple(f'{r}_{a}' for r in REGIONS for a in ANGLES)
LEGACY_MODEL_VIEWS=('front','side','back','three_quarter','full_front','full_side','full_back','full_three_quarter')
LEGACY_WEAR_VIEWS=('front','side','back','three_quarter')
CAPTURE_VIEWS=LEGACY_MODEL_VIEWS+REGIONAL_VIEWS+('photo',)
WEAR_CAPTURE_VIEWS=LEGACY_WEAR_VIEWS+REGIONAL_VIEWS


class CaptureCamera(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    yaw: FiniteFloat | None = Field(default=None, ge=-360, le=360)
    pitch: FiniteFloat | None = Field(default=None, ge=-85, le=85)
    fov: FiniteFloat | None = Field(default=None, ge=5, le=120)
    distance: FiniteFloat | None = Field(default=None, ge=0.05, le=50)
    target: Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)] | None = None

    @model_validator(mode='after')
    def check_target(self):
        if self.target is not None and any(not math.isfinite(v) or abs(v) > 100 for v in self.target):
            raise ValueError('Camera target coordinates must be finite and within ±100 m')
        return self


def normalize_camera_override(camera: CaptureCamera | dict | None) -> dict | None:
    if camera is None:
        return None
    parsed = camera if isinstance(camera, CaptureCamera) else CaptureCamera.model_validate(camera)
    data = {k: v for k, v in parsed.model_dump().items() if v is not None}
    return data or None

def is_regional(view: str) -> bool:
    return view in REGIONAL_VIEWS

def validate_wear_views(views: list[str],maximum: int=6) -> None:
    if (not views or len(views)>maximum or len(set(views))!=len(views)
        or any(v not in WEAR_CAPTURE_VIEWS for v in views)):
        raise ValueError(f'Choose 1-{maximum} distinct supported Dress-up views')

def review_reference(current: dict, baseline: dict | None) -> tuple[dict,str]:
    old=(baseline or {}).get('framing_reference')
    if (old and old.get('model_token')==current['model_token']
        and old.get('root_id')==current['root_id']):
        return {**current,'bounds':old['bounds'],'reference_frame':old['reference_frame']},'baseline_locked'
    return current,'current_model'
