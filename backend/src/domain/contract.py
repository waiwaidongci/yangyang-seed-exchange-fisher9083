"""Input contract for 社区种子交换会纸签物料验收."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-seed-exchange-fisher'
TITLE = '社区种子交换会纸签物料验收'
METHOD = 'Fisher 单变量判别评分'
TEAM = '梅堤社区居民种子交换会的四人入口验收台'
WORKFLOW = '验收员记录外层纸签、纸袋印刷与封口情况，复盘哪些字段能区分包装放行与返写纸签。过去每个摊位都测全套，背景较深的纸签容易被误判，跨摊复用的字段也缺少对照。'
DOWNSTREAM = '向入口验收台发布经留出摊位检验的字段、判别方向和按现场工具工位预算安排的测量卡。'
RESOURCE = 'exchange-packaging-checks'
SAMPLE_FILE = 'meidi-exchange-paper-labels-a17.json'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    desk: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    verdict: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    label_contrast: float = Field(ge=0, le=100)
    label_blank_mm: float = Field(ge=0, le=70)
    closure_overlap_mm: float = Field(ge=0, le=30)
    marker_smear_mm: float = Field(ge=0, le=25)
    paper_gsm: float = Field(ge=50, le=210)
    bag_width_mm: float = Field(ge=30, le=190)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    recommended_fields: int = Field(3, ge=1, le=4)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
