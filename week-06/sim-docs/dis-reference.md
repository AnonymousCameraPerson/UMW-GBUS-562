# DIS Reference Notes for the Scenario Environment

Document ID: DIS-REF-NOTES, version 1.0. Owner: Simulation Engineering.
FICTIONAL TRAINING DATA. These notes summarize how this environment uses Distributed Interactive Simulation (DIS, IEEE 1278.1). Country codes for invented countries (such as 45 for Carcosa) are illustrative, not official.

## Entity State PDU

Every spawned entity is announced on the network with an Entity State PDU (PDU type 1). The fields this environment needs for a new entity are: entity ID, force ID, entity type, location, orientation and linear velocity. The Agentic Scenario Service builds the PDU from the spawn plan, so every spawn step in a plan must provide all of these values.

## Entity ID

An entity ID has three parts written as site-application-entity, for example 1-1-1. Site identifies the simulation site, application identifies the simulation program at that site, and entity is the entity's number within that application. An entity ID must be unique in the exercise. Entity IDs are assigned using the rules in the order of battle.

## Force ID

| Value | Meaning |
|---|---|
| 0 | Other |
| 1 | Friendly (Blue) |
| 2 | Opposing (Red) |
| 3 | Neutral |

## Entity Type Record

The entity type is seven numbers written as kind.domain.country.category.subcategory.specific.extra.

Kind values used in this environment: 1 = platform, 2 = munition.
Domain values for platforms: 1 = land, 2 = air, 3 = surface, 4 = subsurface, 5 = space.
For munitions, domain is the target domain: 6 = anti-surface (anti-ship).

Always use the entity type given for a unit in the unit definitions. Do not invent entity types.

## Location and Orientation

DIS carries locations as geocentric (earth-centered) X, Y, Z coordinates in meters. In this environment, spawn plans give latitude, longitude (decimal degrees, north and east positive) and altitude in meters above sea level, and the Agentic Scenario Service converts them to geocentric coordinates before sending the PDU. Heading is given in degrees clockwise from true north (0 = north, 90 = east). Speed is given in meters per second along the heading.

## Fire and Detonation PDUs

When a munition is launched at a target, the shooter sends a Fire PDU (PDU type 2) naming the firing entity, the target entity and the munition entity. A Detonation PDU (PDU type 3) follows when the munition hits or misses. A spawn plan that includes a fire order must give the munition's entity ID and the target's entity ID. In this environment a spawned missile is its own firing entity.
