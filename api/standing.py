"""The settings of member standing for the dashboard (runbook items 15-3 and 15-5): what `/standing` sets up.

Only settings. A member's standing has no route: it is for staff in Discord, and for the member through `/gdpr data`.
While the review of this feature isn't approved (classes/gdpr/Pending.py), both routes answer 422.
"""
import discord
from pydantic import StrictBool, StrictInt

from api.helpers.setup import Body, asks, setup_router
from classes.kernel.Modules import MODERATION
from classes.standing import Levels, Setup

router = setup_router()


class StandingChanges(Body) :
	"""What to change; anything left out stays. null brings a threshold's default back."""
	thresholds: dict[str, StrictInt | None] = {}
	# Whether Banwatch is asked how many bans it knows.
	banwatch: StrictBool | None = None


def standing_settings(guild: discord.Guild) -> dict :
	limits = Levels.thresholds(guild.id)
	return {
		"thresholds" : {name : {"value" : limits[name], "default" : threshold.default, "lowest" : threshold.lowest,
		                        "highest" : threshold.highest, "about" : threshold.about}
		                for name, threshold in Levels.THRESHOLDS.items()},
		"banwatch"   : Levels.banwatch_on(guild.id),
	}


@router.get("/standing/{guildid}")
async def get_standing_settings(guildid: int, by: discord.Member = asks(MODERATION, scope="cases.settings")) :
	"""What each level takes. Nothing about members."""
	Setup.check_available()
	return standing_settings(by.guild)


@router.put("/standing/{guildid}")
async def change_standing_settings(guildid: int, changes: StandingChanges,
                                   by: discord.Member = asks(MODERATION, scope="cases.settings")) :
	"""Changes thresholds, and the Banwatch switch."""
	Setup.check_banwatch(bool(changes.banwatch))  # before anything is saved
	if changes.thresholds :
		Setup.set_thresholds(by, changes.thresholds)
	if changes.banwatch is not None :
		Setup.switch_banwatch(by, changes.banwatch)
	return standing_settings(by.guild)
