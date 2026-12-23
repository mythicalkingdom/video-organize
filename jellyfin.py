"""Small Jellyfin API client.

Everything reads, except media_updated() and refresh(), which ask the server to
look at files again, set_fields() and identify().
"""

import json
import os
import urllib.parse
import urllib.request

# The server stores characters Windows cannot use in names as private-use code
# points; the Samba mount shows them as the ordinary characters.
SMB_CHARS = str.maketrans("\uf020\uf021\uf022\uf023\uf024\uf025\uf027", '"*:<>?|')


class Jellyfin:
    def __init__(self, cfg):
        self.server = cfg["server"].rstrip("/")
        self.key = cfg["api_key"]
        self.path_map = cfg["path_map"]

    def get(self, path, **query):
        url = self.server + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(url, headers={"Authorization": f'MediaBrowser Token="{self.key}"'})
        with urllib.request.urlopen(req, timeout=300) as reply:
            return json.load(reply)

    def items(self, page=2000, **query):
        """All items matching the query, fetched in pages."""
        start = 0
        while True:
            data = self.get("/Items", StartIndex=start, Limit=page, **query)
            yield from data["Items"]
            start += page
            if start >= data["TotalRecordCount"] or not data["Items"]:
                return

    def local_path(self, server_path):
        """Where a file the server reports can be found on this computer."""
        server_path = server_path.translate(SMB_CHARS)
        for prefix, local in self.path_map.items():
            if server_path.startswith(prefix):
                return os.path.normpath(os.path.join(local, server_path[len(prefix):].lstrip("/")))
        return os.path.normpath(server_path)

    def server_path(self, local_path):
        for prefix, local in self.path_map.items():
            base = os.path.join(os.path.normpath(local), "")     # also right for a drive root
            if local_path.startswith(base):
                rest = local_path[len(base):]
                return prefix.rstrip("/") + "/" + rest.replace(os.sep, "/")
        return local_path

    def post(self, path, body=None, reply=False, **query):
        url = self.server + path + ("?" + urllib.parse.urlencode(query) if query else "")
        req = urllib.request.Request(
            url, data=json.dumps(body).encode() if body is not None else b"", method="POST",
            headers={"Authorization": f'MediaBrowser Token="{self.key}"', "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as answer:
            return json.load(answer) if reply else None

    def search_movie(self, item_id, name, provider_ids=None):
        """Films Jellyfin's online search offers for a title. Changes nothing."""
        info = {"Name": name}
        if provider_ids:
            info["ProviderIds"] = provider_ids
        body = {"SearchInfo": info}
        if item_id:
            body["ItemId"] = item_id
        return self.post("/Items/RemoteSearch/Movie", body, reply=True)

    def identify(self, item_id, result):
        """What Jellyfin's Identify does: match the item to this search result."""
        self.post(f"/Items/RemoteSearch/Apply/{item_id}", result, replaceAllImages="true")

    def refresh(self, item_id):
        """Ask the server to fill in anything it is missing for one item."""
        self.post(f"/Items/{item_id}/Refresh", metadataRefreshMode="FullRefresh", imageRefreshMode="Default",
                  replaceAllMetadata="false", replaceAllImages="false")

    def set_fields(self, user_id, item_id, fields):
        """Change fields of one item, leaving the rest of it as it is."""
        item = self.get(f"/Users/{user_id}/Items/{item_id}")
        item.update(fields)
        self.post(f"/Items/{item_id}", item)

    def media_updated(self, renames):
        """Tell the server about (old, new) local paths."""
        updates = [{"Path": self.server_path(p), "UpdateType": kind}
                   for old, new in renames for p, kind in ((old, "Deleted"), (new, "Created")) if p]
        self.post("/Library/Media/Updated", {"Updates": updates})

    def snapshot(self, progress=print):
        """Everything worth having on record before files are renamed or moved."""
        libraries = self.get("/Library/VirtualFolders")
        progress("Reading items from Jellyfin ...")
        items = list(self.items(
            Recursive="true", IncludeItemTypes="Movie,Series,Season,Episode,Video,MusicVideo",
            Fields="Path,ProviderIds,ProductionYear,MediaSources,DateCreated,OriginalTitle,PartCount"))
        progress("Reading multi-part movies ...")
        for item in items:
            if (item.get("PartCount") or 1) > 1:
                parts = self.get(f"/Videos/{item['Id']}/AdditionalParts")["Items"]
                item["PartPaths"] = [part["Path"] for part in parts if part.get("Path")]
        users = self.get("/Users")
        state = {}
        for user in users:
            progress(f"Reading watched/favorite marks for {user['Name']} ...")
            state[user["Name"]] = {
                flag: [{"Id": i["Id"], "Path": i.get("Path"), "UserData": i.get("UserData")}
                       for i in self.items(userId=user["Id"], Recursive="true", Filters=flag, Fields="Path")]
                for flag in ("IsPlayed", "IsFavorite", "IsResumable")}
        progress("Reading collections and playlists ...")
        groups = []
        for group in self.items(Recursive="true", IncludeItemTypes="BoxSet,Playlist", Fields="Path"):
            members = self.items(userId=users[0]["Id"], ParentId=group["Id"], Fields="Path,ProviderIds")
            groups.append({"Name": group["Name"], "Type": group["Type"], "Id": group["Id"],
                           "Members": [{"Id": m["Id"], "Name": m["Name"], "Path": m.get("Path"),
                                        "ProviderIds": m.get("ProviderIds")} for m in members]})
        for item in items:      # only the paths are needed; the rest is very large
            item["MediaSources"] = [{"Path": m.get("Path")} for m in item.get("MediaSources") or []]
        return {"libraries": libraries, "items": items, "user_state": state, "groups": groups}
