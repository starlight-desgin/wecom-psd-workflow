from typing import Literal
from pydantic import BaseModel, Field, ConfigDict, model_validator


HEIGHT_SUBJECT_NOTE = '人物占比规则：按孩子和合影医生的完整人物范围尽量放大，保留医生和孩子原照片中可见的头部、脸、身体和脚，不新增裁切。孩子高度以照片区域80%为放大目标，遇到医生完整保留的限制时以完整人物为准。前后照片按同一像素/厘米等比例缩放，保留头顶标注和共同鞋底基准，不拉伸人物。'


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Rect(StrictModel):
    x: float = Field(ge=0)
    y: float = Field(ge=0)
    width: float = Field(gt=0, le=20000)
    height: float = Field(gt=0, le=20000)


class TextField(StrictModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,49}$")
    label: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=600)
    layer_id: int = Field(gt=0)
    rect: Rect
    min_size: float = Field(default=8, ge=0.1, le=1296)
    max_size: float = Field(default=72, ge=0.1, le=1296)
    max_lines: int = Field(default=1, ge=1, le=30)
    font: str | None = Field(default=None, max_length=100)
    required: bool = True
    format_template: str | None = Field(default=None, max_length=300)
    align: Literal['left','center','right'] | None = None

    @model_validator(mode="after")
    def check_sizes(self):
        if self.min_size > self.max_size:
            raise ValueError("最小字号不能大于最大字号")
        return self


class VerifiedPhotoAnchors(StrictModel):
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    head_x: float = Field(ge=0)
    head_y: float = Field(ge=0)
    feet_y: float = Field(gt=0)


class PhotoField(StrictModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,49}$")
    label: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=600)
    anchor_layer_id: int = Field(gt=0)
    hide_layer_ids: list[int] = Field(default_factory=list, max_length=50)
    rect: Rect
    fit: Literal["cover", "contain"] = "cover"
    focus_x: float = Field(default=0.5, ge=0, le=1)
    focus_y: float = Field(default=0.5, ge=0, le=1)
    clip_to_anchor: bool = True
    required: bool = True
    annotation_layer_ids: list[int] = Field(default_factory=list, max_length=8)
    annotation_line_id: int | None = Field(default=None, gt=0)
    verified_anchors: VerifiedPhotoAnchors | None = None


class FixedText(StrictModel):
    layer_id: int = Field(gt=0)
    text: str = Field(max_length=1000)
    font: str | None = Field(default=None, max_length=100)


class HeightComparison(StrictModel):
    before_photo: str
    after_photo: str
    before_height_field: str
    after_height_field: str
    baseline_inset: float = Field(default=24, ge=0, le=200)
    subject_height_ratio: float = Field(default=.8, ge=.5, le=.9)
    review_hide_layer_ids: list[int] = Field(default_factory=list, max_length=10)


class DoctorLayer(StrictModel):
    name: str = Field(min_length=2, max_length=30)
    layer_id: int = Field(gt=0)
    campus: Literal['南昌', '南宁'] | None = None

    @property
    def layer_name(self) -> str:
        return f'{self.campus}｜{self.name}' if self.campus else self.name


class VideoCover(StrictModel):
    hospital: str = Field(min_length=1, max_length=80)
    aliases: list[str] = Field(min_length=1, max_length=20)
    doctor_group_id: int = Field(gt=0)
    doctors: list[DoctorLayer] = Field(min_length=1, max_length=100)
    title_field: str = 'title'
    doctor_field: str = 'doctor'
    affiliation_field: str = 'affiliation'

    def doctors_for(self, campus: str) -> list[DoctorLayer]:
        if campus not in self.aliases:
            return []
        return [doctor for doctor in self.doctors if doctor.campus in (None, campus)]


class Mapping(StrictModel):
    version: int = 1
    texts: list[TextField] = Field(min_length=1, max_length=40)
    photos: list[PhotoField] = Field(default_factory=list, max_length=8)
    fixed_texts: list[FixedText] = Field(default_factory=list, max_length=30)
    hide_layer_ids: list[int] = Field(default_factory=list, max_length=100)
    notes: str = Field(default="", max_length=2000)
    height_comparison: HeightComparison | None = None
    video_cover: VideoCover | None = None
    copy_labels: list[str] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def unique_fields(self):
        keys = [item.key for item in self.texts + self.photos]
        if len(keys) != len(set(keys)):
            raise ValueError("字段标识不能重复")
        layers = [item.layer_id for item in self.texts] + [item.layer_id for item in self.fixed_texts]
        if len(layers) != len(set(layers)):
            raise ValueError("文字图层不能重复映射")
        if set(layers) & set(self.hide_layer_ids):
            raise ValueError("不能隐藏映射中的文字图层")
        if self.height_comparison:
            c = self.height_comparison
            if c.before_photo == c.after_photo or not {c.before_photo,c.after_photo} <= {p.key for p in self.photos}:
                raise ValueError("身高对比必须对应两个不同照片字段")
            if not {c.before_height_field,c.after_height_field} <= {t.key for t in self.texts}:
                raise ValueError("身高对比的数字字段不存在")
        if self.video_cover:
            c = self.video_cover
            if self.photos or self.height_comparison:
                raise ValueError('科普封面使用内置医生图层，不能同时配置身高照片。')
            if len({c.title_field,c.doctor_field,c.affiliation_field}) != 3 or not {c.title_field,c.doctor_field,c.affiliation_field} <= {t.key for t in self.texts}:
                raise ValueError('科普封面的标题、医生和署名必须对应三个不同文字字段。')
            if len({(d.campus, d.name) for d in c.doctors}) != len(c.doctors) or len({d.layer_id for d in c.doctors}) != len(c.doctors):
                raise ValueError('科普封面的同院区医生姓名和图层不能重复。')
        return self
