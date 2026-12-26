import inspect
import json
import os
import sys
from glob import glob

from discord import app_commands
from discord.ext import commands

from data.env.loader import load_environment
from project.data import CACHE, VERSION
from resources.configs.ConfigMapping import (
    automod_settings,
    analytics_settings,
    boost_settings,
    ticket_settings,
    case_settings,
    channel_lists,
    channels,
    docs,
    engagement_settings,
    log_channels,
    log_ignore_lists,
    network_settings,
    roles,
    safety_settings,
    server_settings,
    staffmode_settings,
    toggles,
)


class DocGenerator():

    def __init__(self):
        self.command_cache = {}
        self.start()
        self.create_cache_File()

    def start(self):
        print("===Generating Documentation===")
        sys.path.append(os.path.dirname(os.path.abspath(__file__)))
        count = 1

        if os.path.exists('docs/commands/'):
            for f in os.listdir('docs/commands/'):
                os.remove(os.path.join('docs/commands/', f))

        for file in sorted(glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "modules", "*.py"))):

            if os.path.basename(file).lower() in ['logs.py', 'lobbyevents.py', 'QueueTask.py', 'whitelist.py',
                                                'devtools.py', 'inviteinfo.py', 'tasks.py', 'databasetasks.py', 'refresher.py', 'security.py', 'queuetask.py']:
                continue

            self.load_file(file, nav=count)
            count += 1
        # == Generate config docs ==
        self.create_config()

    def load_file(self, file, nav=1):
        name = os.path.splitext(os.path.basename(file))[0]
        document = f"docs/commands/{name}.md"
        if name == "__init__":
            return
        # create the document
        for dirc in ["docs", "docs/commands"]:
            if not os.path.exists(dirc):
                os.mkdir(dirc)

        # add package prefix to name
        module_name = f"modules.{name}"
        module = __import__(module_name, fromlist=[name])

        # The cogs defined in this file; their class name can differ from the file's (Posts.py has PostCommands).
        cogs = [member for member in vars(module).values() if inspect.isclass(member)
                and issubclass(member, commands.Cog) and member.__module__ == module_name]
        if not cogs:
            return

        with open(document, "w", encoding="utf-8") as docfile:
            print(f"- Documenting Module: {name}")
            docfile.write(self.document_header(self.cog_text(cogs[0]), name, nav))
            for tclass in cogs:
                # The prefix is the cog's app-command group, not the file
                # name: Forums.py registers its commands under /forum. Note
                # discord.py sets __cog_group_name__ on every Cog, so only a
                # GroupCog has a real group - a plain Cog's commands are top
                # level and take no prefix at all.
                domain = ""
                if issubclass(tclass, commands.GroupCog):
                    domain = getattr(tclass, "__cog_group_name__", "") or ""

                for name_, member in list(tclass.__dict__.items()):
                    if name_.startswith(("_", "cog", "before_")):
                        continue
                    if isinstance(member, app_commands.Group):
                        # A group inside the cog, such as /forum tagrule.
                        prefix = f"{domain} {member.name}".strip()
                        for command in member.commands:
                            self.command_line(docfile, command, prefix)
                    elif getattr(member, "parent", None) is None:  # a nested group's commands are attributes too
                        self.command_line(docfile, member, domain)

    def cog_text(self, tclass):
        """The cog's own docstring (not one inherited from ModuleCog), else its group description."""
        if tclass.__doc__:
            return inspect.cleandoc(tclass.__doc__)
        text = getattr(tclass, "__cog_group_description__", "") or ""
        return "" if text == "…" else str(text)

    def document_header(self, module, module_name: str, nav, parent = "parent: Commands"):

        return f"""---
layout: default
title: {module_name}
{parent}
nav_order: {nav}
---

<h1>{module_name}</h1>
<h6>version: {VERSION}</h6>
<h6>Documentation automatically generated from docstrings.</h6>

{inspect.getdoc(module) if not isinstance(module, str) else module}


"""

    def command_line(self, docfile, func_obj, domain):
        # Only real commands belong in a command reference. Helper methods on a
        # cog cannot be invoked from Discord, so documenting them invents
        # commands that do not exist.
        if not isinstance(func_obj, (app_commands.Command, commands.Command)):
            return
        # @app_commands.command(name=...) can rename a command away from its
        # method name, and the registered name is what users actually type.
        command_name = func_obj.name
        docstring = ""
        # Check if it's a decorated command with a callback
        if hasattr(func_obj, 'callback'):
            docstring = inspect.getdoc(func_obj.callback)
        # Check if it's a callable function
        elif callable(func_obj):
            docstring = inspect.getdoc(func_obj)

        if not docstring:
            docstring = getattr(func_obj, "description", None)
        if not docstring or docstring == "…":
            docstring = "Missing Documentation"
        if docstring.startswith("skip") or docstring.startswith("[skip]"):
            return

        param_string = ""
        try:
            # Use the callback if it exists, otherwise use the function object itself
            target_func = func_obj.callback if hasattr(func_obj, 'callback') else func_obj
            sig = inspect.signature(target_func)
            # Filter out 'self' and 'interaction' from the parameters
            params = [p for p in sig.parameters if p not in ('self', 'interaction')]
            if params:
                # Format parameters like: <param1> <param2>
                param_string = " " + " ".join([f"<{p}>" for p in params])
        except (ValueError, TypeError):
            print("Could not retrieve signature for function:", command_name)
            # This can happen for objects that are not inspectable
            pass
        usage = f"/{domain.lower()} {command_name}" if domain else f"/{command_name}"
        self.add_command_to_cache(usage, docstring)
        docfile.write(f"### `{usage[1:] if ' ' in domain else command_name}`\n\n"
                      f"**Usage:** `{usage}{param_string}`\n\n"
                      f"> {docstring}\n\n"
                      f"---\n\n")

    def add_command_to_cache(self, usage, docstring):
        # By full name: several groups have an "add" or a "list".
        self.command_cache[usage] = docstring

    def create_cache_File(self):
        print(f"===Creating command cache file===")
        with open(CACHE, "w", encoding="utf-8") as cachefile:
            json.dump(self.command_cache, cachefile, indent=4)
        print("===Command cache file created===")

    def create_config(self):
        with open('docs/config.md', 'w', encoding="utf-8") as configfile:
            configfile.write(self.document_header("", "Configuration", 2, ""))
            configfile.write("\n<h2>Channels</h2>")
            for c in channels:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Roles</h2>")
            for r in roles:
                configfile.write(f"\n\n### {r}\n"
                                 f"{docs.get(r, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Toggles</h2>")
            for t in toggles:
                configfile.write(f"\n\n### {t}\n"
                                 f"{docs.get(t, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Channel lists</h2>")
            for c in channel_lists:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Server</h2>")
            for c in server_settings:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Logging</h2>")
            for c in log_channels + log_ignore_lists:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Engagement</h2>")
            for c in engagement_settings:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Moderation</h2>")
            for c in case_settings + automod_settings:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Boosts</h2>")
            for c in boost_settings:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Analytics</h2>")
            for c in analytics_settings:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Tickets</h2>")
            for c in ticket_settings:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Server networks</h2>")
            for c in network_settings:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Safety</h2>")
            for c in safety_settings:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")
            configfile.write("\n<h2>Staff mode</h2>")
            for c in staffmode_settings:
                configfile.write(f"\n\n### {c}\n"
                                 f"{docs.get(c, 'This config option is missing documentation, let the devs know!')}")




if __name__ == "__main__":
    load_environment()
    DocGenerator()
