"""Compatibility for deed identity fields split out by Land 1.99."""

from typing import Any


WORKSITE_NAMES = {
    'grain': 'Grain Farm', 'wood': 'Logging Camp', 'stone': 'Quarry', 'iron': 'Ore Mine',
    'research': 'Research Hut', 'sps': 'Shard Mine', 'aura': 'Aura Lab',
    'virtulium': 'Sky Nimbus', 'seed': 'Botanical Garden', 'sparkstone': 'Ember Forge',
    'storm': 'Storm Voltaic', 'soul': 'Shadow Siphon', 'helio': 'Weyr Pylon', 'essence': 'Outpost',
}


def joined_deed(deed: dict[str, Any], worksite: dict[str, Any], building: dict[str, Any]) -> dict[str, Any]:
    """Keep legacy fields; fill identity from details already joined by deed_uid.

    Do not merge the whole detail row: its id, timestamps and lifecycle belong to
    the project, not the deed. Staking remains an independent, authoritative row.
    """
    result = dict(deed)
    for field in ('project_type', 'is_construction'):
        if result.get(field) is None:
            value = worksite.get(field)
            if value is None:
                value = building.get(field)
            if value is not None:
                result[field] = value
    for field in ('building_type', 'structure_type'):
        if not result.get(field) and building.get(field):
            result[field] = building[field]
    if isinstance(building.get('specializations'), list):
        result['building_specializations'] = building['specializations']
    if result.get('building_level') is None:
        level = next((source.get(field) for source, field in (
            (deed, 'structure_level'), (building, 'building_level'),
            (building, 'level'), (building, 'structure_level')) if source.get(field) is not None), None)
        if level is not None:
            result['building_level'] = level
    if 'worksite_type' not in result:
        name = worksite.get('worksite_type')
        project = str(result.get('project_type') or worksite.get('project_type') or '')
        if not name and project.startswith('worksite_'):
            name = WORKSITE_NAMES.get(project.removeprefix('worksite_').removesuffix('_construction'))
        structure = result.get('structure_type')
        if not name and structure in (*WORKSITE_NAMES.values(), 'Castle', 'Keep'):
            name = structure
        if not name:
            for kind in ('castle', 'keep'):
                if result.get(kind) or project in (kind, kind + '_operation', kind + '_construction'):
                    name = kind.title()
                    break
        result['worksite_type'] = name
    return result
