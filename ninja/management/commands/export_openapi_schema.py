import json
from pathlib import Path
from typing import Any, Optional

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.urls import NoReverseMatch
from django.urls.base import resolve
from django.utils.module_loading import import_string

from ninja.main import NinjaAPI
from ninja.management.utils import command_docstring
from ninja.responses import NinjaJSONEncoder
from ninja.types import DictStrAny


class Command(BaseCommand):
    """
    Example:

        ```terminal
        python manage.py export_openapi_schema
        ```

        ```terminal
        python manage.py export_openapi_schema --api project.urls.api
        ```

        ```terminal
        python manage.py export_openapi_schema --api project.urls.api --path-params tenant=acme
        ```
    """

    help = "Exports Open API schema"

    def _get_api_instance(self, api_path: Optional[str] = None) -> NinjaAPI:
        if not api_path:
            try:
                return resolve("/api/").func.keywords["api"]  # type: ignore
            except AttributeError:
                raise CommandError(
                    "No NinjaAPI instance found; please specify one with --api"
                ) from None

        try:
            api = import_string(api_path)
        except ImportError:
            raise CommandError(
                f"Module or attribute for {api_path} not found!"
            ) from None

        if not isinstance(api, NinjaAPI):
            raise CommandError(f"{api_path} is not instance of NinjaAPI!")

        return api

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--api",
            dest="api",
            default=None,
            type=str,
            help="Specify api instance module",
        )
        parser.add_argument(
            "--output",
            dest="output",
            default=None,
            type=str,
            help="Output schema to a file (outputs to stdout if omitted).",
        )
        parser.add_argument(
            "--indent", dest="indent", default=None, type=int, help="JSON indent"
        )
        parser.add_argument(
            "--sorted",
            dest="sort_keys",
            default=False,
            action="store_true",
            help="Sort Json keys",
        )
        parser.add_argument(
            "--ensure-ascii",
            dest="ensure_ascii",
            default=False,
            action="store_true",
            help="ensure_ascii for JSON output",
        )
        parser.add_argument(
            "--path-params",
            dest="path_params",
            default=None,
            nargs="*",
            metavar="KEY=VALUE",
            help=(
                "Path params to resolve the API root URL when the API is mounted "
                "on a parametrized path (e.g. --path-params tenant=acme). Makes the "
                "exported schema match what /openapi.json serves for that path."
            ),
        )

    @staticmethod
    def _parse_path_params(items: Optional[list]) -> Optional[DictStrAny]:
        if not items:
            return None
        result: DictStrAny = {}
        for item in items:
            if "=" not in item:
                raise CommandError(
                    f"Invalid --path-params value {item!r}; expected KEY=VALUE"
                )
            key, value = item.split("=", 1)
            result[key] = value
        return result

    def handle(self, *args: Any, **options: Any) -> None:
        api = self._get_api_instance(options["api"])
        path_params = self._parse_path_params(options.get("path_params"))
        try:
            schema = api.get_openapi_schema(path_params=path_params)
        except NoReverseMatch as e:
            raise CommandError(
                "Could not resolve the API root URL. If the API is mounted on a "
                "parametrized path (e.g. /api/<tenant>/), pass the values with "
                "--path-params, for example: --path-params tenant=acme"
            ) from e
        result = json.dumps(
            schema,
            cls=NinjaJSONEncoder,
            indent=options["indent"],
            sort_keys=options["sort_keys"],
            ensure_ascii=options["ensure_ascii"],
        )

        if options["output"]:
            with Path(options["output"]).open("wb") as f:
                f.write(result.encode())
        else:
            self.stdout.write(result)


__doc__ = command_docstring(Command)
