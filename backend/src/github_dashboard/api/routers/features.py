"""The feature switches: which pages, rules and notifications are on, and their thresholds."""

from fastapi import APIRouter, Depends, HTTPException, status

from ... import features
from ...models import Setting
from ..deps import DbDep, get_session
from ..schemas import FeatureIn, FeatureOut

# Every route needs a login.
#: The largest a numeric threshold may be: every one counts days, minutes, runs or percent, for
#: which more is meaningless and far more would overflow the date arithmetic.
MAX_NUMBER = 100_000

router = APIRouter(prefix="/features", tags=["features"], dependencies=[Depends(get_session)])


@router.get("")
async def list_features(db: DbDep) -> list[FeatureOut]:
    """Every feature, in the order the interface lists them."""
    return [_out(state) for state in (await features.load(db)).values()]


@router.put("/{key}")
async def update_feature(key: str, body: FeatureIn, db: DbDep) -> FeatureOut:
    """Switch a feature on or off and set its thresholds.

    Only what differs from the defaults is stored, so a default changed in a later release
    reaches every feature left at it. A threshold the feature does not have, of another type
    than its default, or a number outside 1 to 100,000, is refused with 422.
    """
    feature = features.BY_KEY.get(key)
    if feature is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    for name, value in body.params.items():
        default = feature.params.get(name)
        if default is None or type(value) is not type(default):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid")
        if isinstance(value, int) and not isinstance(value, bool) and not 1 <= value <= MAX_NUMBER:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid")
    override: dict = {}
    if body.enabled != feature.default:
        override["enabled"] = body.enabled
    changed = {n: v for n, v in body.params.items() if v != feature.params[n]}
    if changed:
        override["params"] = changed
    row = await db.get(Setting, key)
    if override:
        if row is None:
            db.add(Setting(key=key, value=override))
        else:
            row.value = override
    elif row is not None:
        await db.delete(row)
    await db.flush()
    return _out((await features.load(db))[key])


def _out(state: features.FeatureState) -> FeatureOut:
    feature = state.feature
    return FeatureOut(
        key=feature.key,
        kind=feature.kind,
        enabled=state.enabled,
        default=feature.default,
        params=state.params,
        defaults=feature.params,
    )
