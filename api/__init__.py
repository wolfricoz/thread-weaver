"""The bot's own API, for the dashboard. main.py serves every router in __all__.

Every request needs the header `X-Auth-Token`, from an address in project/whitelist.py (api/auth/auth.py). That token is
the same for all servers and doesn't say who is asking, so the routes marked with a permission below also need `?user_id=`:
the Discord ID of the member who is logged in on the dashboard, taken from its own login session and never from what the
browser sent. The bot looks that member up and applies the checks of the commands: Discord permissions, staff groups,
their highest role, and who owns the server. No user_id gives 422; someone who may not, or isn't on the server, 403.

What the answers mean: 201 something was made, 404 the server doesn't have it, 409 the module is off, 422 the bot refuses
(the reason is in `detail`), 502 Discord refuses. Send and expect IDs as text. A field that doesn't exist is refused. The
fields of a request are in the class of its body, next to the route.

Other settings are plain `config` keys (ConfigMapping.py): the dashboard writes those itself and calls /config/refresh.

Tickets, cases, infractions and anything else about members have no route. The exceptions are the anti-nuke trusted list, the
approvers of staff mode, and ticket transcripts, which wait for the GDPR review (501 until then); transcripts.py says how to
show one safely.

Actions, such as panic mode, `/lock` or `/feed test`, stay in Discord.

What is needed: "owner" is the server owner; a word with a dot is a staff scope (StaffScopes.py), that comes with a
Discord permission or a staff group; the others are Discord permissions. "token" needs no user_id.

	The bot and its settings: status.py, sentry.py, premium.py, config.py, autosetup.py, settings.py, modules.py
	GET    /status                                                  token
	POST   /ping                                                    token
	GET    /sentry-debug                                            token
	PUT    /premium/update                                          token; reads the premium servers again
	POST   /config/refresh/{guildid}                                token; after writing config keys
	GET    /config/{guildid}/autosetup                              manage_guild; what `/setup` asks (autosetup.py)
	POST   /config/{guildid}/autosetup                              manage_guild; some answers need more, such as the owner
	POST   /config/{guildid}/permissioncheck                        token
	GET    /config/{guildid}/permissions                            token
	POST   /config/{guildid}/changes/log                            token
	GET    /modules/{guildid}                                       token
	PUT    /modules/{guildid}                                       token; user_id to switch Safety off, see /modules switch
	GET    /settings/{guildid}                                      manage_guild; time zone and ignored channels
	PUT    /settings/{guildid}/timezone                             manage_guild
	POST   /settings/{guildid}/ignored                              manage_guild
	DELETE /settings/{guildid}/ignored/{channelid}                  manage_guild

	Forums: forums.py
	GET    /forums/{guildid}                                        manage_guild
	POST   /forums/{guildid}                                        manage_guild
	PUT    /forums/{guildid}/{forumid}                              manage_guild
	DELETE /forums/{guildid}/{forumid}                              manage_guild
	PUT    /forums/{guildid}/{forumid}/solved                       manage_guild
	PUT    /forums/{guildid}/{forumid}/nudge                        manage_guild
	PUT    /forums/{guildid}/{forumid}/sla                          manage_guild
	POST   /forums/{guildid}/{forumid}/patterns                     manage_guild
	DELETE /forums/{guildid}/{forumid}/patterns/{patternid}         manage_guild
	POST   /forums/{guildid}/{forumid}/tagrules                     manage_guild
	DELETE /forums/{guildid}/{forumid}/tagrules/{ruleid}            manage_guild
	POST   /forums/{guildid}/{forumid}/template                     manage_guild
	DELETE /forums/{guildid}/{forumid}/template/{number}            manage_guild
	PUT    /forums/{guildid}/{forumid}/cleanup/{kind}               manage_channels
	DELETE /forums/{guildid}/{forumid}/cleanup/{kind}               manage_channels
	GET    /keepalive/{guildid}                                     manage_threads
	POST   /keepalive/{guildid}                                     manage_threads
	DELETE /keepalive/{guildid}/{targetid}                          manage_threads

	Automod, cases, staff groups and safety: moderation.py, standing.py, safety.py, staffmode.py
	GET    /automod/{guildid}                                       automod.manage
	POST   /automod/{guildid}/rules                                 automod.manage
	PUT    /automod/{guildid}/rules/{ruleid}                        automod.manage
	DELETE /automod/{guildid}/rules/{ruleid}                        automod.manage
	PUT    /automod/{guildid}/retention                             automod.manage
	GET    /moderation/{guildid}                                    cases.settings; points, their expiry and escalation
	PUT    /moderation/{guildid}                                    cases.settings
	PUT    /moderation/{guildid}/escalation/{points}                cases.settings
	DELETE /moderation/{guildid}/escalation/{points}                cases.settings
	GET    /standing/{guildid}                                      cases.settings; 422 until the feature is approved
	PUT    /standing/{guildid}                                      cases.settings
	GET    /staff/{guildid}                                         manage_guild
	POST   /staff/{guildid}/{group}/roles                           owner
	DELETE /staff/{guildid}/roles/{roleid}                          owner
	PUT    /staff/{guildid}/{group}/scopes/{scope}                  owner
	POST   /staff/{guildid}/{group}/reset                           owner
	POST   /staff/{guildid}/{group}/channels                        owner
	DELETE /staff/{guildid}/{group}/channels                        owner
	DELETE /staff/{guildid}/{group}/channels/{channelid}            owner
	GET    /safety/{guildid}                                        safety.panic
	PUT    /safety/{guildid}                                        owner; the alert channel and how long panic mode lasts
	PUT    /safety/{guildid}/antinuke                               owner
	POST   /safety/{guildid}/antinuke/trusted                       owner
	DELETE /safety/{guildid}/antinuke/trusted/{memberid}            owner
	PUT    /safety/{guildid}/raid                                   safety.panic
	POST   /safety/{guildid}/raid/channels                          safety.panic
	DELETE /safety/{guildid}/raid/channels/{channelid}              safety.panic
	GET    /staffmode/{guildid}                                     owner
	PUT    /staffmode/{guildid}                                     owner
	POST   /staffmode/{guildid}/requesters                          owner
	DELETE /staffmode/{guildid}/requesters/{roleid}                 owner
	POST   /staffmode/{guildid}/approvers                           owner
	DELETE /staffmode/{guildid}/approvers/{memberid}                owner
	POST   /staffmode/{guildid}/protected                           owner
	DELETE /staffmode/{guildid}/protected/{channelid}               owner

	Logs: logging.py
	GET    /logging/{guildid}                                       manage_guild
	PUT    /logging/{guildid}/channels/{category}                   manage_guild
	POST   /logging/{guildid}/ignored                               manage_guild
	DELETE /logging/{guildid}/ignored/{itemid}                      manage_guild

	Role panels and boosts: roles.py, boosts.py
	GET    /roles/{guildid}/panels                                  roles.panels
	POST   /roles/{guildid}/panels                                  roles.panels
	PUT    /roles/{guildid}/panels/{panelid}                        roles.panels
	DELETE /roles/{guildid}/panels/{panelid}                        roles.panels
	POST   /roles/{guildid}/panels/{panelid}/post                   roles.panels
	PUT    /roles/{guildid}/panels/{panelid}/roles/{roleid}         roles.panels
	DELETE /roles/{guildid}/panels/{panelid}/roles/{roleid}         roles.panels
	GET    /boosts/{guildid}                                        boosts.manage
	PUT    /boosts/{guildid}/roles                                  boosts.manage; extra roles for boosters
	PUT    /boosts/{guildid}/ready-roles                            boosts.manage; the roles that boosters pick one of
	PUT    /boosts/{guildid}/thank-you                              boosts.manage
	PUT    /boosts/{guildid}/own-roles                              boosts.manage; boosters' own roles: on or off, and what they go under

	Embeds, autoresponders and tags: embeds.py, automation.py
	GET    /embeds/{guildid}                                        embeds.manage
	POST   /embeds/{guildid}                                        embeds.manage
	PUT    /embeds/{guildid}/{embedid}                              embeds.manage
	DELETE /embeds/{guildid}/{embedid}                              embeds.manage
	GET    /automation/{guildid}/autoresponders                     autoresponders.manage
	POST   /automation/{guildid}/autoresponders                     autoresponders.manage
	PUT    /automation/{guildid}/autoresponders/{autoresponderid}   autoresponders.manage
	DELETE /automation/{guildid}/autoresponders/{autoresponderid}   autoresponders.manage
	GET    /automation/{guildid}/tags                               tags.manage
	POST   /automation/{guildid}/tags                               tags.manage
	PUT    /automation/{guildid}/tags/{tagid}                       tags.manage
	DELETE /automation/{guildid}/tags/{tagid}                       tags.manage

	Tickets and modmail: tickets.py
	GET    /tickets/{guildid}                                       tickets.manage
	POST   /tickets/{guildid}/panels                                tickets.manage
	PUT    /tickets/{guildid}/panels/{panelid}                      tickets.manage
	DELETE /tickets/{guildid}/panels/{panelid}                      tickets.manage
	POST   /tickets/{guildid}/panels/{panelid}/post                 tickets.manage
	POST   /tickets/{guildid}/types                                 tickets.manage
	PUT    /tickets/{guildid}/types/{typeid}                        tickets.manage
	DELETE /tickets/{guildid}/types/{typeid}                        tickets.manage
	PUT    /tickets/{guildid}/modmail                               tickets.manage
	DELETE /tickets/{guildid}/modmail                               tickets.manage

	Ticket transcripts: transcripts.py
	GET    /transcripts/{guildid}                                   manage_guild, or the staff role of a ticket type
	GET    /transcripts/{guildid}/{number}                          manage_guild, or the staff role of that ticket's type
	GET    /transcripts/{guildid}/settings                          tickets.manage
	PUT    /transcripts/{guildid}/settings                          tickets.manage
	GET    /transcripts/{guildid}/switch                            manage_guild
	PUT    /transcripts/{guildid}/switch                            manage_guild
	GET    /transcripts/{guildid}/deleted                           manage_guild
	POST   /transcripts/{guildid}/{number}/delete                   manage_guild, or the staff role of that ticket's type
	PUT    /transcripts/{guildid}/{number}/mark                     manage_guild, or the staff role of that ticket's type
	DELETE /transcripts/{guildid}/{number}/mark                     manage_guild, or the staff role of that ticket's type
	PUT    /transcripts/{guildid}/members/{memberid}/mark           manage_guild, or the staff role of a ticket type
	DELETE /transcripts/{guildid}/members/{memberid}/mark           manage_guild, or the staff role of a ticket type

	Counting, suggestions, starboard and feeds: engagement.py, feeds.py
	GET    /engagement/{guildid}                                    engagement.manage
	POST   /engagement/{guildid}/counting                           engagement.manage
	PUT    /engagement/{guildid}/counting/{channelid}               engagement.manage
	DELETE /engagement/{guildid}/counting/{channelid}               engagement.manage
	PUT    /engagement/{guildid}/suggestions                        engagement.manage
	POST   /engagement/{guildid}/suggestions/tags                   engagement.manage
	DELETE /engagement/{guildid}/suggestions                        engagement.manage
	PUT    /engagement/{guildid}/starboard                          engagement.manage
	DELETE /engagement/{guildid}/starboard                          engagement.manage
	GET    /feeds/{guildid}                                         feeds.manage
	POST   /feeds/{guildid}                                         feeds.manage
	PUT    /feeds/{guildid}/{feedid}                                feeds.manage
	DELETE /feeds/{guildid}/{feedid}                                feeds.manage

	Sticky messages, scheduled locks and the weekly digest: utility.py, analytics.py
	GET    /utility/{guildid}/sticky                                channels.sticky
	PUT    /utility/{guildid}/sticky/{channelid}                    channels.sticky
	DELETE /utility/{guildid}/sticky/{channelid}                    channels.sticky
	GET    /utility/{guildid}/locks                                 channels.lock
	POST   /utility/{guildid}/locks                                 channels.lock
	DELETE /utility/{guildid}/locks/{scheduleid}                    channels.lock
	GET    /analytics/{guildid}/digest                              analytics.manage
	PUT    /analytics/{guildid}/digest                              analytics.manage

	Server networks: networks.py
	GET    /networks/{guildid}                                      networks.announce
	POST   /networks/{guildid}                                      owner; starts one, with this server as its home
	DELETE /networks/{guildid}                                      owner; in the home server
	POST   /networks/{guildid}/servers                              owner; of both servers
	DELETE /networks/{guildid}/servers/{serverid}                   owner; this server itself: it leaves
	PUT    /networks/{guildid}/verified                             owner; the role members need before they get synced roles
	PUT    /networks/{guildid}/channel                              networks.announce; where this server gets announcements
	POST   /networks/{guildid}/pairs                                owner; in the home server
	DELETE /networks/{guildid}/pairs/{pairid}                       owner; in the home server
"""
from .status import router as status_router
from .sentry import router as sentry_router
from .premium import router as premium_router
from .config import router as config_router
from .autosetup import router as autosetup_router
from .modules import router as modules_router
from .embeds import router as embeds_router
from .forums import router as forums_router
from .moderation import router as moderation_router
from .safety import router as safety_router
from .standing import router as standing_router
from .staffmode import router as staffmode_router
from .logging import router as logging_router
from .settings import router as settings_router
from .roles import router as roles_router
from .automation import router as automation_router
from .tickets import router as tickets_router
from .transcripts import router as transcripts_router
from .engagement import router as engagement_router
from .feeds import router as feeds_router
from .boosts import router as boosts_router
from .utility import router as utility_router
from .analytics import router as analytics_router
from .networks import router as networks_router

__all__ = ["status_router", "sentry_router", "premium_router", "config_router", "autosetup_router", "modules_router",
           "embeds_router", "forums_router", "moderation_router", "standing_router", "safety_router", "staffmode_router",
           "logging_router", "settings_router", "roles_router", "automation_router", "tickets_router",
           "engagement_router", "feeds_router", "boosts_router", "utility_router", "analytics_router",
           "transcripts_router", "networks_router"]
