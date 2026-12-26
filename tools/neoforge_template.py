"""Generate a small NeoForge 1.21.1 ModDevGradle project with GameTest support."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_MINECRAFT_VERSION = "1.21.1"
DEFAULT_NEO_VERSION = "21.1.268"
DEFAULT_MODDEV_VERSION = "2.0.151"
DEFAULT_PARCHMENT_VERSION = "2024.11.17"
_MOD_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_GROUP_ID_RE = re.compile(r"^[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)+$")


class TemplateError(ValueError):
    """Raised when a project cannot be safely generated."""


def _validate_text(value: str, field: str) -> str:
    value = str(value).strip()
    if not value:
        raise TemplateError(f"{field} must not be empty")
    if any(char in value for char in "\r\n"):
        raise TemplateError(f"{field} must be a single line")
    if any(char in value for char in '\\\"=$#') or "'''" in value:
        raise TemplateError(f"{field} contains a character that cannot be safely written to the generated project")
    return value


def _validate_mod_id(value: str) -> str:
    value = _validate_text(value, "mod_id")
    if not _MOD_ID_RE.fullmatch(value):
        raise TemplateError("mod_id must match [a-z][a-z0-9_]{1,63}")
    return value


def _validate_group_id(value: str) -> str:
    value = _validate_text(value, "group_id")
    if not _GROUP_ID_RE.fullmatch(value):
        raise TemplateError("group_id must be a dotted Java package name")
    return value


def _pascal_case(mod_id: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in mod_id.split("_") if part) or "Mod"


def _render(template: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        template = template.replace(f"__{key}__", value)
    return template.rstrip() + "\n"


def _files(values: dict[str, str]) -> dict[str, str]:
    mod_id = values["MOD_ID"]
    package_path = values["GROUP_ID"].replace(".", "/")
    class_name = values["CLASS_NAME"]
    game_test_class = values["GAME_TEST_CLASS"]
    return {
        "settings.gradle": _render("""pluginManagement {
    repositories {
        gradlePluginPortal()
    }
}

plugins {
    id 'org.gradle.toolchains.foojay-resolver-convention' version '1.0.0'
}

rootProject.name = '__MOD_ID__'
""", values),
        "build.gradle": _render("""plugins {
    id 'java-library'
    id 'maven-publish'
    id 'net.neoforged.moddev' version '__MODDEV_VERSION__'
    id 'idea'
}

tasks.named('wrapper', Wrapper).configure {
    distributionType = Wrapper.DistributionType.BIN
}

version = mod_version
group = mod_group_id

base {
    archivesName = mod_id
}

sourceSets.main.resources {
    srcDir('src/generated/resources')
    exclude("**/*.bbmodel")
    exclude("src/generated/**/.cache")
}

java.toolchain.languageVersion = JavaLanguageVersion.of(21)

neoForge {
    version = project.neo_version

    parchment {
        mappingsVersion = project.parchment_mappings_version
        minecraftVersion = project.parchment_minecraft_version
    }

    runs {
        client {
            client()
            systemProperty 'neoforge.enabledGameTestNamespaces', project.mod_id
        }

        server {
            server()
            programArgument '--nogui'
            systemProperty 'neoforge.enabledGameTestNamespaces', project.mod_id
        }

        gameTestServer {
            type = "gameTestServer"
            systemProperty 'neoforge.enabledGameTestNamespaces', project.mod_id
        }

        data {
            data()
            programArguments.addAll '--mod', project.mod_id, '--all', '--output', file('src/generated/resources/').getAbsolutePath(), '--existing', file('src/main/resources/').getAbsolutePath()
        }

        configureEach {
            systemProperty 'forge.logging.markers', 'REGISTRIES'
            logLevel = org.slf4j.event.Level.DEBUG
        }
    }

    mods {
        "${mod_id}" {
            sourceSet(sourceSets.main)
        }
    }
}

configurations {
    runtimeClasspath.extendsFrom localRuntime
}

dependencies {
}

var generateModMetadata = tasks.register("generateModMetadata", ProcessResources) {
    var replaceProperties = [
            minecraft_version      : minecraft_version,
            minecraft_version_range: minecraft_version_range,
            neo_version            : neo_version,
            loader_version_range   : loader_version_range,
            mod_id                 : mod_id,
            mod_name               : mod_name,
            mod_license            : mod_license,
            mod_version            : mod_version,
    ]
    inputs.properties replaceProperties
    expand replaceProperties
    from "src/main/templates"
    into "build/generated/sources/modMetadata"
}

sourceSets.main.resources.srcDir generateModMetadata
neoForge.ideSyncTask generateModMetadata

publishing {
    publications {
        register('mavenJava', MavenPublication) {
            from components.java
        }
    }
    repositories {
        maven {
            url "file://${project.projectDir}/repo"
        }
    }
}

tasks.withType(JavaCompile).configureEach {
    options.encoding = 'UTF-8'
}

idea {
    module {
        downloadSources = true
        downloadJavadoc = true
    }
}
""", values),
        "gradle.properties": _render("""org.gradle.jvmargs=-Xmx1G
org.gradle.daemon=true
org.gradle.parallel=true
org.gradle.caching=true
org.gradle.configuration-cache=true

parchment_minecraft_version=__MINECRAFT_VERSION__
parchment_mappings_version=__PARCHMENT_VERSION__
minecraft_version=__MINECRAFT_VERSION__
minecraft_version_range=[__MINECRAFT_VERSION__]
neo_version=__NEO_VERSION__
loader_version_range=[1,)

mod_id=__MOD_ID__
mod_name=__MOD_NAME__
mod_license=__MOD_LICENSE__
mod_version=__MOD_VERSION__
mod_group_id=__GROUP_ID__
""", values),
        f"src/main/java/{package_path}/{class_name}.java": _render("""package __GROUP_ID__;

import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.common.Mod;

@Mod(__MOD_ID__.Mod.MOD_ID)
public final class __CLASS_NAME__ {
    public static final String MOD_ID = "__MOD_ID__";

    public __CLASS_NAME__(IEventBus modEventBus) {
    }
}
""".replace("__MOD_ID__.Mod.MOD_ID", "__CLASS_NAME__.MOD_ID"), values),
        f"src/main/java/{package_path}/{game_test_class}.java": _render("""package __GROUP_ID__;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;

public final class __GAME_TEST_CLASS__ {
    private __GAME_TEST_CLASS__() {
    }

    @GameTest(template = "empty")
    public static void smokeTest(GameTestHelper helper) {
        helper.succeed();
    }
}
""", values),
        "src/main/templates/META-INF/neoforge.mods.toml": _render("""modLoader="javafml"
loaderVersion="${loader_version_range}"
license="${mod_license}"

[[mods]]
modId="${mod_id}"
version="${mod_version}"
displayName="${mod_name}"
description='''
__MOD_NAME__ generated by MC-Factory Toolchain.
'''

[[dependencies.${mod_id}]]
modId="neoforge"
type="required"
versionRange="[${neo_version},)"
ordering="NONE"
side="BOTH"

[[dependencies.${mod_id}]]
modId="minecraft"
type="required"
versionRange="${minecraft_version_range}"
ordering="NONE"
side="BOTH"
""", values),
        "src/main/resources/pack.mcmeta": _render("""{
  "pack": {
    "description": "__MOD_NAME__ resources",
    "pack_format": 34
  }
}
""", values),
        f"src/main/resources/assets/{mod_id}/lang/en_us.json": _render("""{
  "itemGroup.__MOD_ID__": "__MOD_NAME__"
}
""", values),
        "README.md": _render("""# __MOD_NAME__

This project was generated by MC-Factory Toolchain for Minecraft __MINECRAFT_VERSION__ and NeoForge __NEO_VERSION__.

## Commands

Use a Java 21 environment and a Gradle installation compatible with ModDevGradle.

```powershell
gradle runClient
gradle runGameTestServer
gradle runData
gradle build
```

The `runGameTestServer` task executes the smoke test in `__GAME_TEST_CLASS__`. Add the generated log or JUnit result to the toolchain report command after a test run.

```powershell
python tools/gametest_report.py run/latest.log --output run/GAME_TEST_REPORT.json
```

The project intentionally does not bundle the Gradle wrapper binary. Run `gradle wrapper` in this directory when you are ready to pin the wrapper distribution for your project.
""", values),
    }


def create_project(
    output: str | Path,
    *,
    mod_id: str,
    mod_name: str | None = None,
    group_id: str | None = None,
    mod_version: str = "0.1.0",
    mod_license: str = "MIT",
    minecraft_version: str = DEFAULT_MINECRAFT_VERSION,
    neo_version: str = DEFAULT_NEO_VERSION,
    moddev_version: str = DEFAULT_MODDEV_VERSION,
    parchment_version: str = DEFAULT_PARCHMENT_VERSION,
) -> dict[str, Any]:
    mod_id = _validate_mod_id(mod_id)
    mod_name = _validate_text(mod_name or _pascal_case(mod_id), "mod_name")
    group_id = _validate_group_id(group_id or f"com.example.{mod_id}")
    mod_version = _validate_text(mod_version, "version")
    mod_license = _validate_text(mod_license, "license")
    minecraft_version = _validate_text(minecraft_version, "minecraft_version")
    neo_version = _validate_text(neo_version, "neo_version")
    moddev_version = _validate_text(moddev_version, "moddev_version")
    parchment_version = _validate_text(parchment_version, "parchment_version")

    destination = Path(output).expanduser().resolve()
    if destination.exists():
        raise TemplateError(f"output already exists: {destination}")
    values = {
        "MOD_ID": mod_id,
        "MOD_NAME": mod_name,
        "GROUP_ID": group_id,
        "MOD_VERSION": mod_version,
        "MOD_LICENSE": mod_license,
        "MINECRAFT_VERSION": minecraft_version,
        "NEO_VERSION": neo_version,
        "MODDEV_VERSION": moddev_version,
        "PARCHMENT_VERSION": parchment_version,
        "CLASS_NAME": _pascal_case(mod_id) + "Mod",
        "GAME_TEST_CLASS": _pascal_case(mod_id) + "GameTests",
    }
    generated = _files(values)
    destination.mkdir(parents=True)
    try:
        for relative, content in generated.items():
            path = destination / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
    except OSError:
        if destination.exists():
            for path in sorted(destination.rglob("*"), reverse=True):
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
            destination.rmdir()
        raise
    return {"output": str(destination), "mod_id": mod_id, "files": len(generated)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a NeoForge 1.21.1 ModDevGradle project")
    parser.add_argument("output", help="new project directory")
    parser.add_argument("--mod-id", required=True)
    parser.add_argument("--mod-name")
    parser.add_argument("--group-id")
    parser.add_argument("--version", dest="mod_version", default="0.1.0")
    parser.add_argument("--license", dest="mod_license", default="MIT")
    parser.add_argument("--minecraft-version", default=DEFAULT_MINECRAFT_VERSION)
    parser.add_argument("--neo-version", default=DEFAULT_NEO_VERSION)
    parser.add_argument("--moddev-version", default=DEFAULT_MODDEV_VERSION)
    parser.add_argument("--parchment-version", default=DEFAULT_PARCHMENT_VERSION)
    args = parser.parse_args(argv)
    try:
        result = create_project(
            args.output,
            mod_id=args.mod_id,
            mod_name=args.mod_name,
            group_id=args.group_id,
            mod_version=args.mod_version,
            mod_license=args.mod_license,
            minecraft_version=args.minecraft_version,
            neo_version=args.neo_version,
            moddev_version=args.moddev_version,
            parchment_version=args.parchment_version,
        )
    except (TemplateError, OSError) as ex:
        print(f"neoforge_template: {ex}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
