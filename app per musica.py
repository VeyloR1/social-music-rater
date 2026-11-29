import base64
import binascii
import io
import logging
import json
import os
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from risonanze_backend import (
    PROFILE_AVATAR_PRESETS,
    SESSION_SECONDS,
    SPOTIFY_REDIRECT_PATH,
    MusicBackend,
    ServiceError,
    load_env_file,
    resolve_fernet_key,
    start_background_sync,
)


# Legge le impostazioni segrete da .env (accanto a questo file), se presente.
load_env_file(Path(__file__).with_name(".env"))


HOST = os.environ.get("RISONANZE_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
LOGGER = logging.getLogger(__name__)
ASSET_DIRECTORY = Path(__file__).with_name("assets")
ASSET_FILES = {
    name: ASSET_DIRECTORY / name
    for name in (
        "home-background.png",
        "group-background.png",
        "sprite-wings.png",
        "icon-stars.png",
        "icon-vinyl.png",
        "icon-crescent.png",
        "scene-blue-night.png",
        "scene-red-dusk.png",
        "scene-dream.png",
        "landscape-gold-lake.png",
        "landscape-gold-night.png",
        "landscape-city.png",
        "sprite-cloud.png",
        "sprite-light.png",
        "sprite-orbit-knot.png",
        "sprite-star.png",
        "mascot.png",
        "avatar-horse.png",
        "avatar-snake.png",
        "avatar-band-olive.png",
        "avatar-band-studio.png",
        "avatar-red-art.png",
        "avatar-color-art.png",
    )
}
PROFILE_AVATAR_ASSETS = {
    preset: f"avatar-{preset}.png"
    for preset in PROFILE_AVATAR_PRESETS
}

PAGE = r"""<!doctype html>
<html lang="it">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#111014">
  <title>Risonanze — la musica in comune</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #111014;
      --panel: #1b191f;
      --panel-soft: #222027;
      --line: #302d35;
      --muted: #a7a1ad;
      --text: #f7f4fa;
      --purple: #c2a4ff;
      --green: #b6f09c;
      --pink: #ff9fc8;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font: 15px/1.5 Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
    }
    button, input, select { font: inherit; }
    button { cursor: pointer; }
    .login-screen { min-height: 100vh; display: grid; place-items: center; padding: 28px 18px; background: linear-gradient(120deg, #111014d9, #111014a6), url("/assets/home-background.png") center / cover fixed, var(--bg); }
    .login-wrap { width: min(100%, 430px); }
    .login-brand { display: flex; align-items: center; justify-content: center; gap: 12px; margin-bottom: 24px; }
    .login-brand .brand-icon { width: 43px; height: 43px; border-radius: 15px; }
    .login-brand .brand-name { font-size: 22px; }
    .login-card { background: #17151bf2; border: 1px solid #ffffff24; border-radius: 20px; padding: clamp(22px, 6vw, 34px); box-shadow: 0 24px 80px #0008; backdrop-filter: blur(14px); }
    .login-card h1 { font-size: 27px; letter-spacing: -.8px; margin: 4px 0 7px; }
    .login-card .subtitle { margin-bottom: 22px; }
    .login-card label { margin-top: 15px; }
    .login-card input { padding: 13px 12px; }
    .login-submit { width: 100%; margin-top: 18px; }
    .login-status { min-height: 20px; color: #ffd1a6; font-size: 12px; margin: 12px 0 0; }
    .login-status.info { color: var(--muted); }
    .login-legal { color: var(--muted); font-size: 11px; text-align: center; margin: 16px 3px 0; }
    .veylor-mark { display: inline-flex; align-items: center; gap: 7px; color: var(--muted); font-size: 11px; letter-spacing: .2px; }
    .veylor-symbol { width: 22px; height: 22px; border-radius: 7px; display: grid; place-items: center; color: #18131f; background: linear-gradient(145deg, #d2b7ff, #97e4ce); }
    .login-credit { display: flex; justify-content: center; margin-top: 19px; }
    .app-credit { padding: 14px 10px 0; }
    .logout-button { color: var(--muted); background: transparent; border: 0; padding: 5px 8px; font-size: 12px; }
    .logout-button:hover { color: var(--text); }
    .app-shell[hidden], .login-screen[hidden] { display: none; }
    .app-shell { position: relative; isolation: isolate; min-height: 100vh; }
    .app-shell::before { content: ""; position: fixed; inset: 0; z-index: -1; pointer-events: none; background: linear-gradient(110deg, #111014f2 0%, #111014de 52%, #111014e8 100%), var(--page-art, url("/assets/home-background.png")) center / cover no-repeat; }
    .layout { min-height: 100vh; display: grid; grid-template-columns: 248px minmax(0, 1fr); }
    aside {
      border-right: 1px solid var(--line);
      padding: 28px 18px;
      display: flex;
      flex-direction: column;
      gap: 34px;
    }
    .brand { display: flex; align-items: center; gap: 11px; padding: 0 10px; }
    .brand-wordmark { min-width: 0; display: grid; gap: 1px; }
    .brand-icon {
      width: 36px; height: 36px; border-radius: 12px; display: grid; place-items: center;
      color: #17121e; background: linear-gradient(140deg, #d7bcff, #a4f1cf); font-weight: 900;
    }
    .brand-name { font-family: "Trebuchet MS", "Segoe UI", ui-sans-serif, sans-serif; font-size: 19px; font-weight: 750; letter-spacing: -.35px; }
    .brand-credit { display: flex; align-items: center; gap: 5px; color: var(--muted); font-size: 10px; font-weight: 550; letter-spacing: .15px; line-height: 1.2; }
    .brand-credit-symbol { color: var(--purple); font-weight: 850; letter-spacing: -1.5px; }
    .nav-label, .eyebrow { color: var(--muted); font-size: 11px; font-weight: 750; letter-spacing: 1.3px; text-transform: uppercase; }
    .nav-label { padding: 0 12px 9px; }
    .nav { display: grid; gap: 5px; }
    .nav button {
      border: 0; background: transparent; color: var(--muted); text-align: left;
      padding: 11px 12px; border-radius: 11px; display: flex; align-items: center; gap: 12px;
    }
    .nav button:hover, .nav button.active { color: var(--text); background: #ffffff10; }
    .nav button.active { box-shadow: inset 2px 0 var(--purple); }
    .nav-icon { width: 20px; text-align: center; font-size: 17px; }
    .device-indicator { display: flex; align-items: center; gap: 9px; color: var(--text); }
    .device-symbol { min-width: 22px; color: var(--purple); font-size: 19px; text-align: center; }
    .device-pill { display: inline-flex; align-items: center; gap: 7px; padding: 7px 11px; border: 1px solid var(--line); border-radius: 999px; background: #ffffff08; color: var(--muted); font-size: 12px; }
    .settings-row { display: flex; align-items: center; justify-content: space-between; gap: 18px; padding: 14px 0; border-top: 1px solid var(--line); }
    .settings-row:first-of-type { border-top: 0; }
    .settings-row label { margin: 0; }
    .profile-image-settings { display: flex; align-items: center; gap: 14px; }
    .profile-image-preview { width: 64px; height: 64px; flex: 0 0 auto; overflow: hidden; display: grid; place-items: center; border: 1px solid var(--line); border-radius: 50%; color: #211a2d; background: #c5a9ee; font-size: 24px; font-weight: 800; }
    .profile-image-preview img { width: 100%; height: 100%; object-fit: cover; }
    .profile-image-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
    .profile-image-actions input[type=file] { display: none; }
    .profile-image-actions label { display: inline-flex; align-items: center; margin: 0; cursor: pointer; }
    .profile-image-status { min-height: 18px; margin: 7px 0 0; color: var(--muted); font-size: 12px; }
    .avatar-presets { display: grid; grid-template-columns: repeat(auto-fit, minmax(88px, 1fr)); gap: 10px; margin-top: 16px; }
    .avatar-preset { min-width: 0; padding: 8px; border: 1px solid var(--line); border-radius: 12px; color: var(--text); background: var(--panel-soft); text-align: center; }
    .avatar-preset[aria-pressed="true"] { border-color: var(--purple); box-shadow: 0 0 0 1px var(--purple); }
    .avatar-preset img { display: block; width: min(100%, 78px); aspect-ratio: 1; margin: 0 auto 6px; border-radius: 50%; object-fit: cover; }
    .avatar-preset span { display: block; overflow: hidden; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
    .theme-options { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
    .theme-option { min-width: 0; border: 1px solid var(--line); border-radius: 14px; color: var(--text); background: var(--panel); padding: 9px; text-align: left; transition: border-color .2s, transform .2s, box-shadow .2s; }
    .theme-option:hover { transform: translateY(-2px); }
    .theme-option[aria-pressed="true"] { border-color: var(--purple); box-shadow: 0 0 0 1px var(--purple); }
    .theme-swatch { display: block; height: 78px; border-radius: 9px; margin-bottom: 9px; background-size: cover; background-position: center; }
    .theme-option strong { display: block; padding: 1px 3px 3px; font-size: 12px; }
    .catalog-results { display: grid; gap: 7px; max-height: 260px; overflow-y: auto; margin-top: 8px; }
    .catalog-result { display: flex; align-items: center; gap: 11px; width: 100%; padding: 8px; border: 1px solid var(--line); border-radius: 10px; background: var(--panel-soft); color: var(--text); text-align: left; }
    .catalog-result:hover, .catalog-result:focus-visible { border-color: var(--purple); }
    .catalog-result img, .selected-catalog-track img { width: 48px; height: 48px; flex: 0 0 auto; border-radius: 7px; object-fit: cover; }
    .catalog-result > span, .selected-catalog-track > span { min-width: 0; display: grid; }
    .catalog-track-title, .catalog-track-artist { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .catalog-track-artist { color: var(--muted); font-size: 12px; }
    .selected-catalog-track { margin-top: 10px; border: 1px solid var(--purple); border-radius: 10px; background: var(--panel-soft); padding: 8px; }
    .selected-catalog-track[hidden] { display: none; }
    .asset-list { display: grid; gap: 8px; margin-top: 14px; }
    .asset-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; background: var(--panel-soft); border-radius: 10px; padding: 10px 12px; }
    .asset-row strong { display: block; font-size: 12px; }
    .asset-row span { color: var(--muted); font-size: 11px; }
    .tier-list { display: grid; gap: 9px; margin: 14px 0; }
    .tier-track { display: grid; grid-template-columns: 28px 42px minmax(0, 1fr) minmax(112px, auto); align-items: center; gap: 10px; padding: 9px; border: 1px solid var(--line); border-radius: 11px; background: var(--panel-soft); }
    .tier-score { color: var(--purple); font-weight: 800; text-align: center; }
    .tier-rating { display: grid; justify-items: end; gap: 3px; }
    .tier-rating strong { font-size: 12px; }
    .tier-rating select { width: 112px; padding: 7px; }
    .sidebar-bottom { margin-top: auto; }
    .group-mini { background: var(--panel); border: 1px solid var(--line); border-radius: 14px; padding: 15px; }
    .group-mini strong { display: block; margin: 8px 0 2px; }
    .group-mini p { margin: 0; color: var(--muted); font-size: 13px; }
    main { min-width: 0; padding: 30px clamp(20px, 4vw, 58px) 60px; max-width: 1500px; width: 100%; margin: 0 auto; }
    .topbar { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 36px; }
    .crumb { color: var(--muted); font-size: 13px; }
    .profile { display: flex; align-items: center; gap: 10px; font-weight: 650; }
    .avatar { position: relative; overflow: hidden; width: 34px; height: 34px; border-radius: 50%; display: grid; place-items: center; color: #211a2d; background: #c5a9ee; font-weight: 800; }
    #profile-avatar-image { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
    #profile-avatar-image[hidden] { display: none; }
    .welcome { display: flex; align-items: end; justify-content: space-between; gap: 20px; margin-bottom: 25px; }
    h1 { font-size: clamp(30px, 4vw, 43px); letter-spacing: -1.7px; line-height: 1.1; margin: 7px 0 8px; }
    .subtitle { color: var(--muted); margin: 0; }
    .primary, .secondary, .quiet {
      border: 0; border-radius: 11px; padding: 11px 16px; font-weight: 700;
      transition: transform .15s, background .15s;
    }
    .primary { color: #1b1524; background: var(--purple); }
    .primary:hover { background: #d3bdff; transform: translateY(-1px); }
    .secondary { color: var(--text); background: #34303a; border: 1px solid #49444f; }
    .secondary:hover { background: #403b48; }
    .quiet { background: transparent; color: var(--muted); padding: 8px; }
    .notice {
      display: flex; gap: 12px; align-items: flex-start; background: #211f26;
      border: 1px solid #37333e; color: #d4ceda; padding: 13px 15px; border-radius: 12px;
      font-size: 13px; margin-bottom: 22px;
    }
    .notice strong { color: var(--text); }
    .notice-icon { color: var(--purple); font-size: 17px; line-height: 1.2; }
    .stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-bottom: 25px; }
    .stat, .card { background: #17151bef; border: 1px solid var(--line); border-radius: 16px; box-shadow: 0 8px 32px #0002; backdrop-filter: blur(12px); }
    .card { transition: border-color .2s, box-shadow .2s; }
    .card:hover { border-color: #ffffff26; box-shadow: 0 12px 36px #0003; }
    .stat { padding: 18px 20px; }
    .stat-head { color: var(--muted); font-size: 13px; display: flex; justify-content: space-between; }
    .stat-value { font-size: 28px; font-weight: 760; letter-spacing: -.8px; margin-top: 5px; }
    .stat-note { color: var(--muted); font-size: 12px; }
    .app-rating-layout { display: grid; grid-template-columns: minmax(0, 1fr) minmax(170px, .55fr); align-items: center; gap: 24px; }
    .app-rating-stars { display: flex; gap: 5px; margin: 12px 0 5px; }
    .app-rating-stars button { border: 0; padding: 2px 4px; background: transparent; color: #77717d; font-size: 32px; line-height: 1; transition: color .15s, transform .15s; }
    .app-rating-stars:not(.is-locked) button:hover { color: var(--purple); transform: translateY(-2px); }
    .app-rating-stars button.is-selected { color: var(--purple); }
    .app-rating-stars.is-locked button { cursor: default; }
    .app-rating-message { min-height: 20px; margin: 8px 0 0; color: var(--muted); font-size: 12px; }
    .app-rating-average { display: grid; gap: 5px; padding: 17px; border: 1px solid var(--line); border-radius: 13px; background: #ffffff06; }
    .app-rating-average strong { font-size: 30px; letter-spacing: -.8px; }
    .app-rating-average span { color: var(--muted); font-size: 12px; }
    .columns { display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(280px, .85fr); gap: 16px; align-items: start; }
    .card { padding: 20px; min-width: 0; }
    .card + .card { margin-top: 16px; }
    .group-hero { position: relative; overflow: hidden; min-height: 208px; display: flex; align-items: end; padding: 23px; margin-bottom: 16px; border: 1px solid #ffffff24; border-radius: 17px; background-image: linear-gradient(90deg, #111014ed 0%, #11101455 100%), var(--group-artwork, url("/assets/group-background.png")), linear-gradient(120deg, #332b40, #25403b); background-position: center; background-size: cover; }
    .group-hero::before { content: ""; position: absolute; top: 8px; right: 24px; width: 170px; height: 170px; background: var(--purple) url("/assets/sprite-wings.png") center / contain no-repeat; -webkit-mask: url("/assets/sprite-wings.png") center / contain no-repeat; mask: url("/assets/sprite-wings.png") center / contain no-repeat; opacity: .35; pointer-events: none; }
    .group-hero::after { content: ""; position: absolute; inset: 0; background: linear-gradient(90deg, #11101468, transparent 80%); pointer-events: none; }
    .group-hero img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; opacity: .63; }
    .group-hero-content { position: relative; z-index: 1; }
    .group-hero h2 { font-size: clamp(22px, 3vw, 29px); margin: 5px 0; }
    .group-hero .small-note { color: #e0d9e7; }
    .group-cover { position: relative; min-height: 140px; display: flex; align-items: end; padding: 16px; overflow: hidden; border-radius: 12px; margin: -4px -4px 15px; background: radial-gradient(ellipse at 75% 15%, #bd9bea99, transparent 45%), linear-gradient(140deg, #302a3c, #26413b); }
    .group-cover img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; opacity: .56; }
    .group-cover span { position: relative; z-index: 1; font-weight: 750; text-shadow: 0 1px 8px #000; }
    .add-group-card { min-height: 220px; display: grid; place-items: center; text-align: center; border-style: dashed; }
    .add-group-icon { color: var(--purple); font-size: 34px; line-height: 1; margin-bottom: 8px; }
    .spotify-connect-card { margin-bottom: 16px; }
    .spotify-connect-layout { display: grid; grid-template-columns: minmax(0, 1fr) 210px; align-items: center; gap: 22px; }
    .spotify-connect-details { min-width: 0; }
    .spotify-connect-actions { display: flex; flex-wrap: wrap; gap: 9px; margin-top: 13px; }
    .spotify-connect-actions button { min-width: 135px; }
    .spotify-status { min-height: 20px; margin: 10px 0 0; color: var(--muted); font-size: 12px; }
    .spotify-client-input { max-width: 460px; margin-top: 8px; }
    .vinyl-player { display: grid; justify-items: center; gap: 8px; padding: 14px; border: 1px solid var(--line); border-radius: 14px; background: #ffffff06; text-align: center; }
    .vinyl-player-heading { color: var(--muted); font-size: 11px; font-weight: 750; letter-spacing: .5px; text-transform: uppercase; }
    .vinyl-play { width: 118px; height: 118px; padding: 0; border: 0; border-radius: 50%; background: transparent; color: white; }
    .vinyl-disc { position: relative; display: grid; place-items: center; width: 118px; height: 118px; overflow: hidden; border: 1px solid #ffffff30; border-radius: 50%; background: repeating-radial-gradient(circle, #29262d 0 2px, #17151a 3px 5px, #302d34 6px 7px); box-shadow: 0 7px 20px #0008; }
    .vinyl-disc::after { position: absolute; width: 36px; height: 36px; border: 3px solid #ffffff70; border-radius: 50%; background: #b896db; content: ""; }
    .vinyl-disc img { position: relative; z-index: 1; width: 42%; height: 42%; border-radius: 50%; object-fit: cover; }
    .vinyl-disc.has-art::after { width: 9px; height: 9px; border: 2px solid #ffffffa0; background: #17151a; }
    .vinyl-disc.is-playing { animation: vinyl-spin 3s linear infinite; }
    @keyframes vinyl-spin { to { transform: rotate(360deg); } }
    .vinyl-play:disabled { cursor: not-allowed; opacity: .6; }
    .vinyl-track-title { max-width: 100%; overflow: hidden; font-size: 12px; font-weight: 700; text-overflow: ellipsis; white-space: nowrap; }
    .vinyl-track-artist, .vinyl-status { max-width: 100%; color: var(--muted); font-size: 11px; }
    .vinyl-status { min-height: 16px; }
    .podium { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; align-items: end; margin: 8px 0 16px; }
    .podium-item { min-width: 0; text-align: center; background: var(--panel-soft); border: 1px solid var(--line); border-radius: 12px; padding: 10px 8px; }
    .podium-item:first-child { transform: translateY(9px); }
    .podium-item:nth-child(2) { padding-top: 16px; border-color: #8d78a9; }
    .podium-item:nth-child(3) { transform: translateY(16px); }
    .podium-art { width: min(100%, 112px); aspect-ratio: 1; margin: 0 auto 8px; display: grid; place-items: center; overflow: hidden; border-radius: 9px; color: var(--purple); background: linear-gradient(145deg, #42374f, #253934); font-size: 27px; }
    .podium-art img { width: 100%; height: 100%; object-fit: cover; }
    .podium-rank { color: var(--purple); font-size: 11px; font-weight: 800; letter-spacing: .5px; text-transform: uppercase; }
    .podium-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; font-weight: 700; }
    .podium-artist, .podium-count { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--muted); font-size: 11px; }
    .section-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 17px; }
    h2 { font-size: 17px; letter-spacing: -.3px; margin: 0; }
    .small-note { color: var(--muted); font-size: 12px; }
    .track-list { display: grid; }
    .track { display: grid; grid-template-columns: 25px 42px minmax(0, 1fr) auto; align-items: center; gap: 12px; padding: 11px 0; border-top: 1px solid #2a272f; }
    .track:first-child { border-top: 0; }
    .rank { color: var(--muted); font-size: 13px; text-align: center; }
    .cover { width: 42px; height: 42px; border-radius: 9px; display: grid; place-items: center; font-size: 19px; background: linear-gradient(145deg, #53416b, #b888a0); }
    .track:nth-child(3n) .cover { background: linear-gradient(145deg, #314c50, #8a9e78); }
    .track:nth-child(3n + 1) .cover { background: linear-gradient(145deg, #494567, #bd8f91); }
    .track-title { font-weight: 700; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .track-artist { color: var(--muted); font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .plays { text-align: right; white-space: nowrap; }
    .plays strong { display: block; font-size: 13px; }
    .plays span { color: var(--muted); font-size: 11px; }
    .provider { display: inline-flex; align-items: center; gap: 5px; color: var(--muted); font-size: 11px; }
    .provider-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--green); }
    .platform-chips { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 15px; }
    .platform-chip { display: inline-flex; align-items: center; gap: 7px; min-height: 34px; padding: 6px 10px; border: 1px solid var(--line); border-radius: 999px; background: #ffffff06; color: var(--muted); font-size: 11px; }
    .platform-chip img { width: 19px; height: 19px; object-fit: contain; }
    .platform-chip strong { color: var(--text); font-weight: 650; }
    .provider.amazon .provider-dot { background: #83c8ff; }
    .group-row { display: flex; align-items: center; gap: 12px; padding: 12px 0; border-top: 1px solid #2a272f; }
    .group-row:first-of-type { border-top: 0; }
    .group-members { display: flex; flex-wrap: wrap; gap: 9px; margin: 10px 0; }
    .group-member { display: flex; align-items: center; gap: 6px; color: var(--muted); font-size: 12px; }
    .group-member-avatar { width: 30px; height: 30px; flex: 0 0 auto; overflow: hidden; display: grid; place-items: center; border-radius: 50%; color: #211a2d; background: #c5a9ee; font-weight: 800; }
    .group-member-avatar img { width: 100%; height: 100%; object-fit: cover; }
    .group-art { width: 45px; height: 45px; flex: 0 0 auto; border-radius: 13px; display: grid; place-items: center; background: #3a3047; font-size: 19px; }
    .group-meta { min-width: 0; flex: 1; }
    .group-meta strong { display: block; }
    .group-meta span { color: var(--muted); font-size: 12px; }
    .group-actions { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; margin-top: 13px; }
    .leave-group-button { border: 1px solid var(--line); border-radius: 11px; padding: 8px 12px; }
    .leave-group-button:hover { color: var(--text); background: #ffffff0a; }
    .group-arrow { color: var(--muted); }
    .playlist { display: flex; gap: 13px; align-items: center; padding: 10px 0; border-top: 1px solid #2a272f; }
    .playlist-art { height: 45px; width: 45px; border-radius: 10px; display: grid; place-items: center; flex: 0 0 auto; background: linear-gradient(145deg, #8272a2, #d28c91); font-size: 20px; }
    .playlist:nth-child(3) .playlist-art { background: linear-gradient(145deg, #49736b, #b8b177); }
    .playlist strong { display: block; }
    .playlist span { color: var(--muted); font-size: 12px; }
    .activity { display: grid; gap: 14px; }
    .activity-line { display: flex; gap: 11px; align-items: flex-start; }
    .activity-avatar { width: 28px; height: 28px; border-radius: 50%; display: grid; place-items: center; background: #40374d; font-size: 12px; flex: 0 0 auto; }
    .activity-text { color: #ddd8e2; font-size: 12px; }
    .activity-text strong { color: var(--text); }
    .activity-time { color: var(--muted); display: block; font-size: 11px; margin-top: 2px; }
    .empty { color: var(--muted); padding: 18px 0 5px; text-align: center; font-size: 13px; }
    .page-view { display: none; }
    .page-view.active { display: block; }
    .view-intro { margin-bottom: 22px; }
    .view-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
    .view-grid .card + .card { margin-top: 0; }
    .modal-backdrop { position: fixed; inset: 0; background: #08070bbf; display: none; place-items: center; padding: 18px; z-index: 4; }
    .modal-backdrop.open { display: grid; }
    .modal { width: min(100%, 460px); max-height: calc(100vh - 36px); overflow-y: auto; overscroll-behavior: contain; background: #201e25; border: 1px solid #3b3742; border-radius: 18px; padding: 23px; box-shadow: 0 25px 90px #0009; }
    .modal-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 18px; }
    .modal-head h2 { font-size: 20px; }
    .close { border: 0; background: transparent; color: var(--muted); font-size: 23px; }
    label { display: block; color: #d6d1dc; font-size: 12px; font-weight: 650; margin: 13px 0 6px; }
    input, select { width: 100%; background: #151419; border: 1px solid #3a3740; border-radius: 9px; color: var(--text); padding: 11px 12px; outline: none; }
    input:focus, select:focus { border-color: var(--purple); }
    .modal-actions { display: flex; justify-content: flex-end; gap: 9px; margin-top: 20px; }
    .toast { position: fixed; bottom: 22px; left: 50%; transform: translate(-50%, 20px); opacity: 0; background: var(--purple); color: #201829; font-weight: 700; padding: 11px 16px; border-radius: 12px; transition: .2s; pointer-events: none; z-index: 8; box-shadow: 0 8px 28px #0005; }
    .toast.show { transform: translate(-50%, 0); opacity: 1; }
    .mobile-menu { display: none; }
    button:focus-visible, a:focus-visible, input:focus-visible, select:focus-visible { outline: 2px solid var(--purple); outline-offset: 3px; }
    @media (max-width: 900px) {
      .layout { grid-template-columns: 205px minmax(0, 1fr); }
      .columns { grid-template-columns: 1fr; }
      .spotify-connect-layout { grid-template-columns: minmax(0, 1fr) 180px; }
      .app-rating-layout { grid-template-columns: minmax(0, 1fr) minmax(150px, .55fr); }
      .vinyl-play, .vinyl-disc { width: 102px; height: 102px; }
      .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .theme-options { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    }
    @media (max-width: 640px) {
      .layout { display: block; }
      aside { position: sticky; z-index: 2; top: 0; padding: 11px 15px; background: #111014f2; border-right: 0; border-bottom: 1px solid var(--line); display: block; backdrop-filter: blur(18px); }
      .brand { padding: 0; }
      .nav-label, .sidebar-bottom { display: none; }
      .nav { display: flex; overflow-x: auto; margin-top: 10px; gap: 3px; }
      .nav button { padding: 8px 10px; white-space: nowrap; font-size: 12px; }
      main { padding: 21px 16px 45px; }
      .topbar { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 10px 8px; margin-bottom: 27px; }
      .topbar .crumb { grid-column: 1; grid-row: 1; align-self: center; }
      .topbar .profile { grid-column: 2; grid-row: 1; gap: 7px; font-size: 12px; }
      .topbar .device-pill { grid-column: 1 / -1; grid-row: 2; width: fit-content; }
      .welcome { align-items: flex-start; flex-direction: column; }
      .stats { gap: 8px; }
      .stat { padding: 13px 12px; }
      .stat-value { font-size: 23px; }
      .stat-note { font-size: 10px; }
      .stat-head { font-size: 11px; }
      .card { padding: 16px; }
      .view-grid { grid-template-columns: 1fr; }
      .spotify-connect-layout { grid-template-columns: 1fr; }
      .app-rating-layout { grid-template-columns: 1fr; gap: 14px; }
      .vinyl-player { grid-template-columns: auto minmax(0, 1fr); justify-items: start; text-align: left; }
      .vinyl-player-heading, .vinyl-status { grid-column: 2; }
      .vinyl-play { grid-column: 1; grid-row: 1 / span 4; }
      .vinyl-track-title, .vinyl-track-artist { grid-column: 2; }
      .vinyl-play, .vinyl-disc { width: 84px; height: 84px; }
      .tier-track { grid-template-columns: 22px 36px minmax(0, 1fr); gap: 8px; }
      .tier-track .tier-rating { grid-column: 3; justify-items: start; }
      .topbar { align-items: flex-start; }
      .device-pill { font-size: 10px; padding: 6px 9px; }
      .theme-swatch { height: 64px; }
    }
    @media (prefers-reduced-motion: reduce) { *, *::before, *::after { scroll-behavior: auto !important; transition-duration: .01ms !important; } }
  </style>
</head>
<body>
  <section class="login-screen" id="login-screen">
    <div class="login-wrap">
      <div class="login-brand">
        <div class="brand-icon" aria-hidden="true"><svg width="23" height="23" viewBox="0 0 24 24" fill="none"><path d="M4 5h4l4 14 4-14h4l-6.1 18h-3.8L4 5Z" fill="currentColor"/><path d="m15.3 5 2.8 3.2" stroke="#6b587e" stroke-width="1.7" stroke-linecap="round"/></svg></div>
        <div class="brand-name">Risonanze</div>
      </div>
      <div class="login-card">
        <div class="eyebrow">Il tuo spazio musicale</div>
        <h1>Accedi al tuo spazio musicale</h1>
        <p class="subtitle">La tua musica, raccolta in uno spazio tutto tuo.</p>
        <form id="login-form">
          <label for="login-username">Username</label>
          <input id="login-username" type="text" autocomplete="username" minlength="3" maxlength="24" pattern="[A-Za-z0-9._]+" placeholder="Es. lorenzomusic" required>
          <label for="login-password">Password (almeno 8 caratteri)</label>
          <input id="login-password" type="password" autocomplete="current-password" minlength="8" placeholder="Password" required>
          <button class="primary login-submit" type="submit">Accedi</button>
          <button class="quiet" id="toggle-auth-mode" type="button">Crea un account nuovo</button>
          <button class="quiet" id="forgot-password" type="button">Password dimenticata?</button>
          <p class="login-status" id="login-status" role="status" aria-live="polite"></p>
        </form>
      </div>
    </div>
  </section>
  <div class="layout app-shell" id="app-shell" hidden>
    <aside>
      <div class="brand">
        <div class="brand-icon" aria-label="VeyloR1">|-/</div>
        <div class="brand-wordmark">
          <div class="brand-name">Risonanze</div>
          <div class="brand-credit"><span class="brand-credit-symbol" aria-hidden="true">|-/</span><span>by VeyloR1</span></div>
        </div>
      </div>
      <div>
        <div class="nav-label">Il tuo spazio</div>
        <nav class="nav" aria-label="Navigazione principale">
          <button class="active" data-page="home"><span class="nav-icon">♫</span>La mia musica</button>
          <button data-page="groups"><span class="nav-icon">♧</span>I miei gruppi</button>
          <button data-page="playlists"><span class="nav-icon">♫</span>Playlist</button>
          <button data-page="settings"><span class="nav-icon">⚙</span>Impostazioni</button>
        </nav>
      </div>
      <div class="sidebar-bottom">
        <div class="group-mini">
          <span class="eyebrow">Il tuo spazio</span>
          <strong id="sidebar-username">—</strong>
          <p id="sidebar-summary">Ancora nessun gruppo</p>
        </div>
      </div>
    </aside>
    <main>
      <div class="topbar">
        <span class="crumb">La tua musica, insieme</span>
        <span class="device-pill"><span class="device-symbol" id="device-symbol" aria-hidden="true">◉</span><strong id="listening-platform">Stai usando Risonanze da: …</strong></span>
        <div class="profile"><div class="avatar" id="profile-avatar"><span id="profile-avatar-initial">?</span><img id="profile-avatar-image" alt="" hidden></div><span id="profile-username">—</span><button class="logout-button" data-logout>Esci</button></div>
      </div>

      <section class="page-view active" id="page-home">
        <div class="welcome">
          <div><div class="eyebrow">Il tuo profilo</div><h1>La mia musica</h1><p class="subtitle">Ogni ascolto racconta qualcosa di te.</p></div>
        </div>
        <section class="card spotify-connect-card">
          <div class="spotify-connect-layout">
            <div class="spotify-connect-details">
              <div class="section-head"><div><h2>La tua cronologia</h2><span class="small-note">Collega il tuo account per vedere gli ascolti recenti</span></div><span class="provider"><span class="provider-dot"></span>Spotify</span></div>
              <div class="spotify-connect-actions">
                <button class="primary" id="spotify-connect" type="button">Collega account Spotify</button>
                <button class="secondary" id="spotify-sync" type="button" disabled>Aggiorna ascolti</button>
                <button class="quiet" id="spotify-disconnect" type="button" hidden>Disconnetti</button>
              </div>
              <p class="spotify-status" id="spotify-status" role="status" aria-live="polite">Non collegato.</p>
              <div class="platform-chips" aria-label="Stato dei servizi musicali">
                <span class="platform-chip"><img src="/assets/icon-vinyl.png" alt=""><strong>Spotify</strong><span id="spotify-chip-status">Non collegato</span></span>
                <span class="platform-chip"><img src="/assets/icon-stars.png" alt=""><strong>Amazon Music</strong><span>Non disponibile</span></span>
                <span class="platform-chip"><img src="/assets/icon-crescent.png" alt=""><strong>YouTube Music</strong><span>Non disponibile</span></span>
              </div>
            </div>
            <div id="latest-track-vinyl"></div>
          </div>
        </section>
        <div class="stats">
          <div class="stat"><div class="stat-head"><span>Ascolti registrati</span><span>♫</span></div><div class="stat-value" id="stat-listens">0</div><div class="stat-note">con il tuo username</div></div>
          <div class="stat"><div class="stat-head"><span>Artisti ascoltati</span><span>✧</span></div><div class="stat-value" id="stat-artists">0</div><div class="stat-note">nella tua raccolta</div></div>
          <div class="stat"><div class="stat-head"><span>Età musicale</span><span>◷</span></div><div class="stat-value" id="stat-age">—</div><div class="stat-note" id="stat-age-note">anno mediano dei brani importati</div></div>
          <div class="stat"><div class="stat-head"><span>Media dei miei voti</span><span>★</span></div><div class="stat-value" id="stat-my-rating-average">—</div><div class="stat-note" id="stat-my-rating-count">nessun voto dato</div></div>
        </div>
        <div id="home-featured-group"></div>
        <div class="columns">
          <div>
            <section class="card">
              <div class="section-head"><div><h2>I brani che ascolto</h2><span class="small-note">I tuoi ascolti più frequenti</span></div></div>
              <div id="personal-podium"></div>
              <div class="track-list" id="top-tracks"></div>
            </section>
            <section class="card">
              <div class="section-head"><div><h2>La tua cronologia</h2><span class="small-note">Aggiungi i brani che hai ascoltato</span></div><button class="secondary" data-modal="manual-listen-modal">＋ Aggiungi brano</button></div>
              <div class="track-list" id="my-tracks"></div>
            </section>
            <section class="card">
              <div class="section-head"><div><h2>Le tue playlist</h2><span class="small-note">La tua colonna sonora</span></div><button class="quiet" data-page="playlists">Vedi tutte ↗</button></div>
              <div id="playlist-preview"></div>
            </section>
          </div>
          <div>
            <section class="card">
              <div class="section-head"><div><h2>I tuoi gruppi</h2><span class="small-note">Ascoltate insieme</span></div><button class="quiet" data-page="groups">Tutti</button></div>
              <div id="group-preview"></div>
              <button class="secondary" style="width:100%;margin-top:12px" data-modal="group-modal">＋ Aggiungi gruppo</button>
            </section>
            <section class="card">
              <div class="section-head"><h2>Ultimi ascolti dei gruppi</h2><span class="small-note">Novità recenti</span></div>
              <div class="activity" id="activity-list"></div>
            </section>
          </div>
        </div>
      </section>

      <section class="page-view" id="page-groups">
        <div class="view-intro"><div class="eyebrow">La musica in compagnia</div><h1>I miei gruppi</h1><p class="subtitle">Confrontate i vostri ascolti e scoprite cosa avete in comune.</p></div>
        <section class="card" style="margin-bottom:16px">
          <div class="section-head"><div><h2>Unisciti a un gruppo</h2><span class="small-note">Apri un invito ricevuto o incolla il codice condiviso da un membro.</span></div></div>
          <form id="join-group-form" style="display:flex;gap:10px;align-items:end"><div style="flex:1"><label for="join-group-code">Codice invito</label><input id="join-group-code" required maxlength="64" placeholder="Incolla il codice o apri il link"></div><button class="primary" type="submit">Entra nel gruppo</button></form>
        </section>
        <div class="view-grid" id="all-groups"></div>
      </section>

      <section class="page-view" id="page-playlists">
        <div class="view-intro"><div class="eyebrow">La tua collezione</div><h1>Playlist</h1><p class="subtitle">Raccogli i link delle playlist che vuoi ritrovare.</p></div>
        <div class="view-grid" id="all-playlists"></div>
        <button class="primary" style="margin-top:16px" data-modal="import-playlist-modal">↗ Importa link playlist</button>
        <button class="secondary" style="margin:16px 0 0 8px" data-modal="playlist-modal">＋ Crea una playlist</button>
      </section>

      <section class="page-view" id="page-settings">
        <div class="view-intro"><div class="eyebrow">Il tuo spazio</div><h1>Impostazioni</h1><p class="subtitle">Personalizza colori, suoni e grafiche di Risonanze.</p></div>
        <section class="card">
          <div class="section-head"><div><h2>Immagine profilo</h2><span class="small-note">Importa una foto dal tuo dispositivo (PNG, JPG o WebP, massimo 2 MB).</span></div></div>
          <div class="profile-image-settings">
            <div class="profile-image-preview" id="profile-image-preview"><span id="profile-image-initial">?</span><img id="profile-image-preview-img" alt="" hidden></div>
            <div>
              <div class="profile-image-actions">
                <label class="secondary" for="profile-image-file">Importa immagine</label>
                <input id="profile-image-file" type="file" accept="image/png,image/jpeg,image/webp">
                <button class="quiet" id="remove-profile-image" type="button" hidden>Rimuovi immagine</button>
              </div>
              <p class="profile-image-status" id="profile-image-status" role="status" aria-live="polite"></p>
            </div>
          </div>
          <div class="small-note" style="margin-top:16px">Oppure scegli un avatar già pronto. Gli altri membri dei tuoi gruppi potranno vederlo.</div>
          <div class="avatar-presets" aria-label="Avatar predefiniti">
            <button class="avatar-preset" type="button" data-avatar-preset="horse" aria-pressed="false"><img src="/assets/avatar-horse.png" alt=""><span>Cavallo</span></button>
            <button class="avatar-preset" type="button" data-avatar-preset="snake" aria-pressed="false"><img src="/assets/avatar-snake.png" alt=""><span>Serpente</span></button>
            <button class="avatar-preset" type="button" data-avatar-preset="band-olive" aria-pressed="false"><img src="/assets/avatar-band-olive.png" alt=""><span>Band · verde</span></button>
            <button class="avatar-preset" type="button" data-avatar-preset="band-studio" aria-pressed="false"><img src="/assets/avatar-band-studio.png" alt=""><span>Band · studio</span></button>
            <button class="avatar-preset" type="button" data-avatar-preset="red-art" aria-pressed="false"><img src="/assets/avatar-red-art.png" alt=""><span>Arte · rosso</span></button>
            <button class="avatar-preset" type="button" data-avatar-preset="color-art" aria-pressed="false"><img src="/assets/avatar-color-art.png" alt=""><span>Arte · colori</span></button>
          </div>
        </section>
        <section class="card">
          <div class="section-head"><div><h2>Lingua</h2><span class="small-note">Scegli la lingua dell'interfaccia.</span></div></div>
          <div class="settings-row"><label for="language-select"><strong>Lingua dell'interfaccia</strong></label><select id="language-select" style="max-width:180px"><option value="it">Italiano</option><option value="en">English</option></select></div>
        </section>
        <section class="card">
          <div class="section-head"><div><h2>Scegli la tua atmosfera</h2><span class="small-note">Colori e paesaggi cambiano insieme al tema.</span></div></div>
          <div class="theme-options" id="theme-options">
            <button type="button" class="theme-option" data-theme="violet" aria-pressed="false"><span class="theme-swatch" style="background-image:linear-gradient(180deg,#11101400,#11101488),url('/assets/home-background.png')"></span><strong>Luna cremisi <span class="small-note">(predefinito)</span></strong></button>
            <button type="button" class="theme-option" data-theme="ocean" aria-pressed="false"><span class="theme-swatch" style="background-image:linear-gradient(180deg,#11101400,#11101488),url('/assets/landscape-gold-lake.png')"></span><strong>Riva dorata</strong></button>
            <button type="button" class="theme-option" data-theme="forest" aria-pressed="false"><span class="theme-swatch" style="background-image:linear-gradient(180deg,#11101400,#11101488),url('/assets/landscape-city.png')"></span><strong>Città silenziosa</strong></button>
          </div>
        </section>
        <section class="card">
          <div class="section-head"><div><h2>Suoni</h2><span class="small-note">Un piccolo suono cambia con l'atmosfera scelta.</span></div></div>
          <div class="settings-row"><label for="click-sounds-enabled"><strong>Suono al clic</strong></label><input id="click-sounds-enabled" type="checkbox" style="width:22px;height:22px;accent-color:var(--purple)"></div>
        </section>
      </section>

        <section class="card app-rating-card" id="app-rating-footer" aria-labelledby="app-rating-title" style="margin-top:24px">
          <div class="app-rating-layout">
            <div>
              <div class="eyebrow">Una nota per Risonanze</div>
              <h2 id="app-rating-title">Com'è stata la tua esperienza?</h2>
              <p class="small-note" id="app-rating-guidance">Scegli una stella: il tuo voto resterà per sempre.</p>
              <div class="app-rating-stars" id="app-rating-stars" role="group" aria-label="Valuta Risonanze">
                <button type="button" data-app-rating="1" aria-label="1 stella" aria-pressed="false">★</button>
                <button type="button" data-app-rating="2" aria-label="2 stelle" aria-pressed="false">★</button>
                <button type="button" data-app-rating="3" aria-label="3 stelle" aria-pressed="false">★</button>
                <button type="button" data-app-rating="4" aria-label="4 stelle" aria-pressed="false">★</button>
                <button type="button" data-app-rating="5" aria-label="5 stelle" aria-pressed="false">★</button>
              </div>
              <p class="app-rating-message" id="app-rating-message" role="status" aria-live="polite">Grazie per ogni nota che aggiungi a Risonanze.</p>
            </div>
            <div class="app-rating-average">
              <div class="eyebrow">Media della community</div>
              <strong id="app-rating-average">—</strong>
              <span id="app-rating-count">Ancora nessuna valutazione. Potresti essere la prima nota!</span>
            </div>
          </div>
        </section>
    </main>
  </div>

  <div class="modal-backdrop" id="group-modal" role="dialog" aria-modal="true" aria-labelledby="group-title">
    <form class="modal" id="group-form">
      <div class="modal-head"><h2 id="group-title">Crea un gruppo</h2><button class="close" type="button" aria-label="Chiudi">×</button></div>
      <div class="small-note">Crea uno spazio per confrontare la musica con amici e familiari.</div>
      <label for="group-name">Nome del gruppo</label><input id="group-name" required maxlength="50" placeholder="Es. Musica in macchina">
      <div class="modal-actions"><button class="secondary close" type="button">Annulla</button><button class="primary" type="submit">Crea gruppo</button></div>
    </form>
  </div>
  <div class="modal-backdrop" id="manual-listen-modal" role="dialog" aria-modal="true" aria-labelledby="manual-listen-title">
    <form class="modal" id="manual-listen-form">
      <div class="modal-head"><h2 id="manual-listen-title">Aggiungi un brano alla cronologia</h2><button class="close" type="button" aria-label="Chiudi">×</button></div>
      <div class="small-note">Cerca nel catalogo musicale e seleziona il brano: aggiungeremo anche la copertina.</div>
      <label for="manual-track-search">Titolo o artista</label>
      <div class="spotify-connect-actions"><input id="manual-track-search" type="search" maxlength="100" placeholder="Es. Bohemian Rhapsody" style="flex:1;min-width:0"><button class="secondary" id="manual-track-search-button" type="button">Cerca</button></div>
      <p class="spotify-status" id="manual-search-status" role="status" aria-live="polite"></p>
      <div class="catalog-results" id="manual-track-results"></div>
      <div class="track selected-catalog-track" id="manual-track-selected" hidden></div>
      <label for="manual-track-played-at">Data e ora (facoltative)</label><input id="manual-track-played-at" type="datetime-local">
      <div class="modal-actions"><button class="secondary close" type="button">Annulla</button><button class="primary" id="manual-track-submit" type="submit" disabled>Aggiungi alla cronologia</button></div>
    </form>
  </div>
  <div class="modal-backdrop" id="playlist-modal" role="dialog" aria-modal="true" aria-labelledby="playlist-title">
    <form class="modal" id="playlist-form">
      <div class="modal-head"><h2 id="playlist-title">Crea una playlist</h2><button class="close" type="button" aria-label="Chiudi">×</button></div>
      <div class="small-note">Dai un nome alla tua raccolta.</div>
      <label for="playlist-name">Nome della playlist</label><input id="playlist-name" required maxlength="50" placeholder="Es. Viaggio al mare">
      <label for="playlist-group">Gruppo</label><select id="playlist-group"></select>
      <div class="modal-actions"><button class="secondary close" type="button">Annulla</button><button class="primary" type="submit">Crea playlist</button></div>
    </form>
  </div>
  <div class="modal-backdrop" id="import-playlist-modal" role="dialog" aria-modal="true" aria-labelledby="import-playlist-title">
    <form class="modal" id="import-playlist-form">
      <div class="modal-head"><h2 id="import-playlist-title">Aggiungi una playlist</h2><button class="close" type="button" aria-label="Chiudi">×</button></div>
      <div class="small-note">Incolla il link della playlist. Si aprirà nell'app musicale originale.</div>
      <label for="import-playlist-url">Link Spotify, Amazon Music o YouTube Music</label><input id="import-playlist-url" type="url" required placeholder="https://...">
      <label for="import-playlist-name">Nome da mostrare</label><input id="import-playlist-name" required maxlength="50" placeholder="Es. Le nostre preferite">
      <label for="import-playlist-group">Gruppo</label><select id="import-playlist-group"></select>
      <div class="small-note" style="margin-top:12px">I link restano salvati in questo browser.</div>
      <div class="modal-actions"><button class="secondary close" type="button">Annulla</button><button class="primary" type="submit">Aggiungi link</button></div>
    </form>
  </div>
  <div class="toast" id="toast" role="status" aria-live="polite"></div>

  <script>
    const englishTranslations = {
      "Il tuo spazio musicale": "Your music space",
      "Accedi al tuo spazio musicale": "Sign in to your music space",
      "La tua musica, raccolta in uno spazio tutto tuo.": "Your music, gathered in a space of your own.",
      "Password (almeno 8 caratteri)": "Password (at least 8 characters)",
      "Es. lorenzomusic": "e.g. lorenzomusic",
      "Accedi": "Sign in",
      "Crea un account nuovo": "Create a new account",
      "Password dimenticata?": "Forgot password?",
      "Per reimpostare la password, contatta un amministratore.": "To reset your password, contact an administrator.",
      "Immagine profilo": "Profile picture",
      "Importa una foto dal tuo dispositivo (PNG, JPG o WebP, massimo 2 MB).": "Import a photo from your device (PNG, JPG, or WebP, up to 2 MB).",
      "Importa immagine": "Import image",
      "Rimuovi immagine": "Remove image",
      "Oppure scegli un avatar già pronto. Gli altri membri dei tuoi gruppi potranno vederlo.": "Or choose a preset avatar. Other members of your groups will be able to see it.",
      "Avatar predefiniti": "Preset avatars",
      "Cavallo": "Horse",
      "Serpente": "Snake",
      "Band · verde": "Band · green",
      "Band · studio": "Band · studio",
      "Arte · rosso": "Art · red",
      "Arte · colori": "Art · colors",
      "Seleziona un'immagine PNG, JPG o WebP valida (massimo 2 MB).": "Choose a valid PNG, JPG, or WebP image (up to 2 MB).",
      "Importazione immagine in corso…": "Importing image…",
      "Immagine profilo aggiornata.": "Profile picture updated.",
      "Immagine profilo rimossa.": "Profile picture removed.",
      "Aggiornamento immagine profilo…": "Updating profile picture…",
      "Avatar predefinito aggiornato.": "Preset avatar updated.",
      "Impossibile aggiornare l'immagine.": "Unable to update the picture.",
      "Il tuo spazio": "Your space",
      "Navigazione principale": "Main navigation",
      "La mia musica": "My music",
      "I miei gruppi": "My groups",
      "Impostazioni": "Settings",
      "Ancora nessun gruppo": "No groups yet",
      "La tua musica, insieme": "Your music, together",
      "Stai usando Risonanze da: ": "Using Risonanze on: ",
      "dispositivo non identificato": "unidentified device",
      "Esci": "Sign out",
      "Il tuo profilo": "Your profile",
      "Ogni ascolto racconta qualcosa di te.": "Every listen tells a story about you.",
      "Collega il tuo account per vedere gli ascolti recenti": "Connect your account to see recent listening activity",
      "Collega account Spotify": "Connect Spotify account",
      "Aggiorna ascolti": "Refresh listening history",
      "Disconnetti": "Disconnect",
      "Non collegato.": "Not connected.",
      "Ultimo brano ascoltato": "Last track listened to",
      "Anteprima breve del catalogo": "Short catalog preview",
      "Collega Spotify per mostrare l'ultimo brano.": "Connect Spotify to show your latest track.",
      "Nessuna anteprima disponibile per questo brano.": "No preview is available for this track.",
      "Anteprima pronta · circa 30 secondi": "Preview ready · about 30 seconds",
      "Ricerca dell'anteprima…": "Searching for a preview…",
      "Anteprima non riproducibile in questo browser.": "Preview cannot be played in this browser.",
      "Riproduci anteprima": "Play preview",
      "Metti in pausa": "Pause",
      "Spotify collegato come ": "Spotify connected as ",
      "ultimo controllo: ": "last checked: ",
      "Collegato come ": "Connected as ",
      "Stato dei servizi musicali": "Music service status",
      "Non collegato": "Not connected",
      "Non disponibile": "Unavailable",
      "Ascolti registrati": "Recorded plays",
      "con il tuo username": "with your username",
      "Artisti ascoltati": "Artists listened to",
      "nella tua raccolta": "in your collection",
      "Età musicale": "Musical age",
      "anno mediano dei brani importati": "median release year of imported tracks",
      "Media dei miei voti": "My average rating",
      "nessun voto dato": "no ratings yet",
      "I brani che ascolto": "Tracks I listen to",
      "I tuoi ascolti più frequenti": "Your most-played tracks",
      "Ascolti recenti": "Recent listening",
      "La tua cronologia": "Your listening history",
      "Aggiungi i brani che hai ascoltato": "Add tracks you have listened to",
      "＋ Aggiungi brano": "＋ Add track",
      "Aggiungi un brano alla cronologia": "Add a track to your history",
      "Cerca nel catalogo musicale e seleziona il brano: aggiungeremo anche la copertina.": "Search the music catalog and select a track: its cover will be added too.",
      "Titolo o artista": "Track title or artist",
      "Es. Bohemian Rhapsody": "e.g. Bohemian Rhapsody",
      "Cerca": "Search",
      "Nessun brano trovato. Prova con un'altra ricerca.": "No tracks found. Try another search.",
      "Cerca almeno 2 caratteri.": "Enter at least 2 characters to search.",
      "Seleziona un brano dai risultati.": "Select a track from the results.",
      "Seleziona un brano valido dal catalogo.": "Select a valid track from the catalog.",
      "Il catalogo musicale non è al momento raggiungibile.": "The music catalog is currently unavailable.",
      "Seleziona ": "Select ",
      " di ": " by ",
      "Selezionato:": "Selected:",
      "Ricerca in corso…": "Searching…",
      " risultati · Catalogo musicale": " results · Music catalog",
      "Data e ora (facoltative)": "Date and time (optional)",
      "Aggiungi alla cronologia": "Add to history",
      "Catalogo musicale": "Music catalog",
      "Brano aggiunto alla cronologia.": "Track added to your history.",
      "Questo ascolto è già presente nella cronologia.": "This listen is already in your history.",
      "Non hai ancora brani nella cronologia. Aggiungili manualmente o collega Spotify.": "Your history is empty. Add tracks manually or connect Spotify.",
      "Titolo e artista sono obbligatori.": "Track title and artist are required.",
      "Titolo e artista devono avere al massimo 200 caratteri.": "Track title and artist must be no more than 200 characters.",
      "La data di ascolto non è valida.": "The listening date is invalid.",
      "La data di ascolto non può essere nel futuro.": "The listening date cannot be in the future.",
      "L'anno di uscita non è valido.": "The release year is invalid.",
      "L'album selezionato non è valido.": "The selected album is invalid.",
      "La durata selezionata non è valida.": "The selected duration is invalid.",
      "La copertina selezionata non è valida.": "The selected cover is invalid.",
      "Il catalogo musicale ha restituito una risposta non valida.": "The music catalog returned an invalid response.",
      "Importati automaticamente": "Imported automatically",
      "Le tue playlist": "Your playlists",
      "La tua colonna sonora": "Your soundtrack",
      "Vedi tutte ↗": "View all ↗",
      "I tuoi gruppi": "Your groups",
      "Ascoltate insieme": "Listening together",
      "Tutti": "All",
      "＋ Aggiungi gruppo": "＋ Add group",
      "Ultimi ascolti dei gruppi": "Latest group listening",
      "Novità recenti": "Recent activity",
      "La musica in compagnia": "Music with friends",
      "Confrontate i vostri ascolti e scoprite cosa avete in comune.": "Compare what you listen to and discover what you have in common.",
      "Unisciti a un gruppo": "Join a group",
      "Apri un invito ricevuto o incolla il codice condiviso da un membro.": "Open an invitation or paste a code shared by a member.",
      "Codice invito": "Invite code",
      "Incolla il codice o apri il link": "Paste the code or open the link",
      "Entra nel gruppo": "Join group",
      "La tua collezione": "Your collection",
      "Raccogli i link delle playlist che vuoi ritrovare.": "Save links to playlists you want to find again.",
      "↗ Importa link playlist": "↗ Import playlist link",
      "＋ Crea una playlist": "＋ Create a playlist",
      "Personalizza colori, suoni e grafiche di Risonanze.": "Customize Risonanze's colors, sounds, and artwork.",
      "Lingua": "Language",
      "Lingua dell'interfaccia": "Interface language",
      "Scegli la lingua dell'interfaccia.": "Choose the interface language.",
      "Scegli la tua atmosfera": "Choose your atmosphere",
      "Colori e paesaggi cambiano insieme al tema.": "Colors and scenery change with the theme.",
      "Luna cremisi ": "Crimson moon ",
      "Luna cremisi": "Crimson moon",
      "(predefinito)": "(default)",
      "Riva dorata": "Golden shore",
      "Città silenziosa": "Quiet city",
      "Suoni": "Sounds",
      "Un piccolo suono cambia con l'atmosfera scelta.": "A little sound changes with your chosen atmosphere.",
      "Suono al clic": "Click sound",
      "Crea un gruppo": "Create a group",
      "Chiudi": "Close",
      "Crea uno spazio per confrontare la musica con amici e familiari.": "Create a space to compare music with friends and family.",
      "Nome del gruppo": "Group name",
      "Es. Musica in macchina": "e.g. Road trip music",
      "Annulla": "Cancel",
      "Crea gruppo": "Create group",
      "Crea una playlist": "Create a playlist",
      "Dai un nome alla tua raccolta.": "Give your collection a name.",
      "Nome della playlist": "Playlist name",
      "Es. Viaggio al mare": "e.g. Road trip",
      "Gruppo": "Group",
      "Crea playlist": "Create playlist",
      "Aggiungi una playlist": "Add a playlist",
      "Incolla il link della playlist. Si aprirà nell'app musicale originale.": "Paste the playlist link. It will open in the original music app.",
      "Link Spotify, Amazon Music o YouTube Music": "Spotify, Amazon Music, or YouTube Music link",
      "Nome da mostrare": "Display name",
      "Es. Le nostre preferite": "e.g. Our favorites",
      "I link restano salvati in questo browser.": "Links are saved in this browser.",
      "Aggiungi link": "Add link",
      "Podio dei brani più ascoltati": "Most-played tracks podium",
      "Collega Spotify per importare gli ascolti recenti disponibili.": "Connect Spotify to import available recent listening history.",
      "Il gruppo con più ascolti": "The group's most-played tracks",
      "Crea il tuo primo gruppo.": "Create your first group.",
      "Tier list": "Rankings",
      "Ordine per media dei voti · da 1 a 10": "Ranked by average rating · from 1 to 10",
      "Ancora senza voti": "No ratings yet",
      "Il tuo voto": "Your rating",
      "Vota ": "Rate ",
      "Una nota per Risonanze": "A note for Risonanze",
      "Com'è stata la tua esperienza?": "How was your experience?",
      "Scegli una stella: il tuo voto resterà per sempre.": "Choose a star: your rating is permanent.",
      "La tua stella è arrivata: grazie per aver valutato Risonanze!": "Your star has arrived: thanks for rating Risonanze!",
      "Grazie per ogni nota che aggiungi a Risonanze.": "Thank you for every note you add to Risonanze.",
      "Media della community": "Community average",
      "Ancora nessuna valutazione. Potresti essere la prima nota!": "No ratings yet. You could be the first note!",
      "valutazione": "rating",
      "valutazioni": "ratings",
      "Grazie! La tua stella fa brillare Risonanze. ✨": "Thank you! Your star makes Risonanze shine. ✨",
      "Grazie, hai aggiunto un bel ritornello alla nostra musica. 💜": "Thank you for adding a lovely chorus to our music. 💜",
      "Grazie per il tuo feedback: ogni nota ci aiuta a migliorare. 🎶": "Thanks for your feedback: every note helps us improve. 🎶",
      "Grazie per la sincerità: ci aiuti a trovare il ritmo giusto.": "Thanks for your honesty: you help us find the right rhythm.",
      "Grazie per avercelo detto. Ascolteremo il tuo feedback.": "Thanks for telling us. We'll listen to your feedback.",
      "Hai già lasciato la tua valutazione: non può essere modificata.": "You already left your rating; it can't be changed.",
      "Scegli da 1 a 5 stelle.": "Choose from 1 to 5 stars.",
      "Esci dal gruppo": "Leave group",
      "Vuoi uscire da questo gruppo? I tuoi voti nel gruppo verranno rimossi.": "Leave this group? Your ratings in it will be removed.",
      "Vuoi uscire da questo gruppo? Se sei il proprietario, la proprietà passerà al membro che è nel gruppo da più tempo. Se sei l'ultimo membro, il gruppo verrà eliminato.": "Leave this group? If you're the owner, ownership will pass to the longest-standing member. If you're the last member, the group will be deleted.",
      "Hai lasciato il gruppo.": "You left the group.",
      "Sei uscito: la proprietà del gruppo è stata trasferita.": "You left; group ownership has been transferred.",
      "Sei uscito e il gruppo è stato eliminato perché eri l'ultimo membro.": "You left and the group was deleted because you were the last member.",
      "Non fai parte di questo gruppo.": "You are not a member of this group.",
      "I brani importati dai membri appariranno qui.": "Tracks imported by group members will appear here.",
      "Invita una persona": "Invite someone",
      "Aggiungi gruppo": "Add group",
      "Crea uno spazio per condividere la musica.": "Create a space to share music.",
      "Apri playlist ↗": "Open playlist ↗",
      "Aggiungi il link della tua prima playlist.": "Add the link to your first playlist.",
      "Collegamento ": "Connected to ",
      " · i brani si aprono nell'app musicale": " · tracks open in the music app",
      " · salvata in questo browser": " · saved in this browser",
      "Apri su ": "Open on ",
      "link ": "link ",
      "Sei entrato nel gruppo.": "You joined the group.",
      "Prima crea un gruppo.": "Create a group first.",
      "Link d'invito copiato: condividilo con la persona.": "Invite link copied: share it with them.",
      "Copia e condividi questo link d'invito:": "Copy and share this invite link:",
      "Voto salvato nel gruppo.": "Rating saved to the group.",
      "Per l'immagine usa un link https valido.": "Use a valid HTTPS link for the image.",
      "Gruppo creato. Ora puoi invitare altri membri.": "Group created. You can now invite other members.",
      "Playlist creata.": "Playlist created.",
      "Incolla un link https valido a una playlist supportata.": "Paste a valid HTTPS link to a supported playlist.",
      "Link della playlist aggiunto al gruppo.": "Playlist link added to the group.",
      "Importati ": "Imported ",
      " nuovi ascolti Spotify.": " new Spotify plays.",
      "Spotify aggiornato: nessun nuovo ascolto recente.": "Spotify is up to date: no new recent plays.",
      "Spotify collegato · ultimo controllo: ": "Spotify connected · last checked: ",
      "Account Spotify collegato.": "Spotify account connected.",
      "Collegamento Spotify non riuscito: ": "Spotify connection failed: ",
      "Autorizzazione Spotify annullata.": "Spotify authorization was cancelled.",
      "Spotify è collegato. Accedi con il tuo account Risonanze per vedere la cronologia.": "Spotify is connected. Sign in to Risonanze to view your history.",
      "in attesa": "pending",
      "Collega Spotify per registrare automaticamente gli ascolti recenti disponibili.": "Connect Spotify to automatically record available recent listening history.",
      "Collegato": "Connected",
      "Hai già un account? Accedi": "Already have an account? Sign in",
      "Crea account": "Create account",
      "Crea il tuo account": "Create your account",
      "Non sono riuscito": "Unable to",
      "Richiesta non riuscita (HTTP ": "Request failed (HTTP ",
      "gruppi": "groups",
      "gruppo": "group",
      "ascolti": "plays",
      "ascolto": "play",
      "membri": "members",
      "membro": "member",
      "persone": "people",
      "persona": "person",
      "voti": "ratings",
      "voto": "rating",
      "voti dati": "ratings given",
      "voto dato": "rating given",
      "brani": "tracks",
      "anni": "years",
      "tuo": "yours",
      "ha ascoltato": "listened to",
      "brano più ascoltato:": "most-played track:",
      "aggiungi ascolti per scoprire il vostro preferito": "add plays to discover your favorite",
      "anno mediano dei brani ascoltati (": "median release year of tracks listened to (",
      "), da tutte le cronologie importate": "), across all imported histories",
      "nessun anno di uscita disponibile negli ascolti importati": "no release years available in imported listening history",
      "I brani compariranno qui quando la cronologia Spotify verrà sincronizzata.": "Tracks will appear here when your Spotify history syncs.",
      "Gli ascolti importati appariranno qui.": "Imported plays will appear here.",
      "ascoltato": "listened to",
      "Il link resta salvato in questo browser.": "The link is saved in this browser.",
      "Questo username è già registrato.": "This username is already registered.",
      "Username o password non corretti.": "Incorrect username or password.",
      "La password deve contenere almeno 8 caratteri.": "Password must be at least 8 characters long.",
      "Lo username deve avere 3-24 caratteri: lettere, numeri, punto o underscore.": "Username must be 3–24 characters: letters, numbers, periods, or underscores.",
      "Spotify non configurato: imposta RISONANZE_FERNET_KEY sul server.": "Spotify is not configured: set RISONANZE_FERNET_KEY on the server.",
      "Spotify non configurato: mancano le variabili OAuth richieste sul server.": "Spotify is not configured: the required OAuth variables are missing on the server.",
      "Collega prima il tuo account Spotify.": "Connect your Spotify account first.",
      "La sessione è scaduta. Accedi di nuovo.": "Your session has expired. Please sign in again.",
      "Richiesta troppo grande.": "Request is too large.",
      "Richiesta JSON non valida.": "Invalid JSON request.",
      "Richiesta cross-origin rifiutata.": "Cross-origin request rejected.",
      "L'immagine del gruppo deve usare un URL HTTPS valido.": "The group image must use a valid HTTPS URL.",
      "Il nome del gruppo deve avere da 1 a 50 caratteri.": "Group name must be between 1 and 50 characters.",
      "Hai già creato un gruppo con questo nome.": "You already created a group with this name.",
      "Gruppo non trovato.": "Group not found.",
      "Codice invito non valido.": "Invalid invite code.",
      "Invito inesistente o scaduto.": "Invitation does not exist or has expired.",
      "Il voto deve essere un numero intero da 1 a 10.": "Rating must be a whole number from 1 to 10.",
      "Il brano non appartiene alla cronologia del gruppo.": "This track is not in the group's listening history.",
      "Risorsa non trovata.": "Resource not found.",
      "Pagina non trovata.": "Page not found.",
      "Accedi per continuare.": "Sign in to continue."
    };
    const translationEntries = Object.entries(englishTranslations).sort((left, right) => right[0].length - left[0].length);
    const starter = { listens: [], groups: [], playlists: [] };
    const usernameKey = "risonanze-username";
    const preferenceKeyPrefix = "risonanze-settings-v1:";
    const themes = {
      violet: { bg: "#110f16", panel: "#1b1821", soft: "#25212b", line: "#3c303d", muted: "#b6aab9", text: "#fbf5fa", accent: "#ee8496", green: "#c7d7ab", pink: "#e2a4b8", pageArt: 'url("/assets/home-background.png")', groupArtwork: 'url("/assets/group-background.png")', wave: "sine", notes: [587.33, 783.99, 987.77] },
      ocean: { bg: "#10131b", panel: "#191d29", soft: "#222938", line: "#394052", muted: "#b2b6c4", text: "#f5f4fb", accent: "#e8c66f", green: "#a8d7c8", pink: "#edb58e", pageArt: 'url("/assets/landscape-gold-night.png")', groupArtwork: 'url("/assets/landscape-gold-lake.png")', wave: "triangle", notes: [523.25, 659.25, 783.99] },
      forest: { bg: "#11140f", panel: "#1a1e18", soft: "#252b21", line: "#3a4434", muted: "#b2baaa", text: "#f4f7f0", accent: "#c6d08a", green: "#91d0ad", pink: "#dbb5a1", pageArt: 'url("/assets/landscape-city.png")', groupArtwork: 'url("/assets/scene-dream.png")', wave: "triangle", notes: [392, 493.88, 587.33] }
    };
    let currentUsername = "";
    let spotifySyncInProgress = false;
    let spotifyConnected = false;
    let profileHasAvatar = false;
    let profileAvatarVersion = Date.now();
    let spotifyDisplayName = "";
    let vinylAudio = null;
    let vinylPreviewKey = "";
    let vinylPreviewReady = false;
    let vinylPreviewGeneration = 0;
    let latestSpotifyTrack = null;
    let authMode = "login";
    let serverListens = [];
    let serverGroups = [];
    let myRatingAverage = null;
    let myRatingCount = 0;
    let appRatingSummary = { average: null, count: 0, my_rating: null };
    let appRatingSubmitting = false;
    let appRatingPreview = 0;
    let manualTrackResults = [];
    let selectedManualTrack = null;
    let userPreferences = { theme: "violet", clickSounds: true, language: "it" };
    let clickAudioContext = null;
    const originalTextNodes = new WeakMap();
    const originalAttributes = new WeakMap();
    const savedUsername = localStorage.getItem(usernameKey);
    if (savedUsername) document.getElementById("login-username").value = savedUsername;
    let data = structuredClone(starter);
    function userStorageKey(username) {
      return `risonanze-user-data-v1:${username.toLowerCase()}`;
    }
    function loadUserData(username) {
      try {
        const saved = localStorage.getItem(userStorageKey(username));
        const parsed = saved ? JSON.parse(saved) : structuredClone(starter);
        if (!parsed || !Array.isArray(parsed.listens) || !Array.isArray(parsed.groups) || !Array.isArray(parsed.playlists)) throw new Error("Dati non validi");
        return parsed;
      } catch (error) {
        console.error("Impossibile leggere i dati locali dell'utente:", error);
        return structuredClone(starter);
      }
    }
    function save() {
      if (currentUsername) localStorage.setItem(userStorageKey(currentUsername), JSON.stringify(data));
    }
    function savePreferences() {
      if (currentUsername) localStorage.setItem(preferenceKeyPrefix + currentUsername.toLowerCase(), JSON.stringify(userPreferences));
    }
    function translateText(value) {
      if (userPreferences.language !== "en" || !value) return value;
      if (Object.hasOwn(englishTranslations, value)) return englishTranslations[value];
      return translationEntries.reduce((translated, [italian, english]) => translated.replaceAll(italian, english), value);
    }
    function translatePage() {
      const language = userPreferences.language === "en" ? "en" : "it";
      document.documentElement.lang = language;
      document.title = language === "en" ? "Risonanze — music in common" : "Risonanze — la musica in comune";
      const textWalker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      let textNode;
      while ((textNode = textWalker.nextNode())) {
        if (textNode.parentElement.closest(".track-title, .track-artist, .catalog-track-title, .catalog-track-artist, .group-cover span, .group-hero h2, .playlist-art, .podium-title, .podium-artist, .activity-text strong, .group-meta strong, .avatar, #profile-username, #sidebar-username, option")) continue;
        if (!originalTextNodes.has(textNode)) originalTextNodes.set(textNode, textNode.nodeValue);
        const original = originalTextNodes.get(textNode);
        const leading = original.match(/^\s*/)[0];
        const trailing = original.match(/\s*$/)[0];
        const content = original.slice(leading.length, original.length - trailing.length);
        textNode.nodeValue = `${leading}${language === "en" ? translateText(content) : content}${trailing}`;
      }
      const translatableAttributes = ["placeholder", "aria-label", "title"];
      document.querySelectorAll("*").forEach(element => {
        if (element.matches(".track-title, .track-artist, .catalog-track-title, .catalog-track-artist, .group-cover span, .group-hero h2, .playlist-art, .podium-title, .podium-artist, .activity-text strong, .group-meta strong, .avatar, #profile-username, #sidebar-username, option")) return;
        translatableAttributes.forEach(attribute => {
          if (!element.hasAttribute(attribute)) return;
          let originals = originalAttributes.get(element);
          if (!originals) {
            originals = new Map();
            originalAttributes.set(element, originals);
          }
          if (!originals.has(attribute)) originals.set(attribute, element.getAttribute(attribute));
          const original = originals.get(attribute);
          element.setAttribute(attribute, language === "en" ? translateText(original) : original);
        });
      });
      const languageSelect = document.getElementById("language-select");
      if (languageSelect) languageSelect.value = language;
    }
    function applyPreferences() {
      const palette = themes[userPreferences.theme] || themes.violet;
      for (const name of ["bg", "panel", "soft", "line", "muted", "text", "green", "pink"]) {
        document.documentElement.style.setProperty(`--${name === "soft" ? "panel-soft" : name}`, palette[name]);
      }
      document.documentElement.style.setProperty("--purple", palette.accent);
      document.documentElement.style.setProperty("--page-art", palette.pageArt);
      document.documentElement.style.setProperty("--group-artwork", palette.groupArtwork);
      document.documentElement.dataset.theme = userPreferences.theme;
      document.querySelectorAll("[data-theme]").forEach(button => {
        button.setAttribute("aria-pressed", String(button.dataset.theme === userPreferences.theme));
      });
      document.getElementById("click-sounds-enabled").checked = userPreferences.clickSounds;
      translatePage();
    }
    function loadPreferences(username) {
      const saved = localStorage.getItem(preferenceKeyPrefix + username.toLowerCase());
      if (saved) {
        try {
          const parsed = JSON.parse(saved);
          userPreferences = {
            theme: Object.hasOwn(themes, parsed.theme) ? parsed.theme : "violet",
            clickSounds: parsed.clickSounds !== false,
            language: parsed.language === "en" ? "en" : "it"
          };
        } catch (error) {
          console.error("Impossibile leggere le impostazioni salvate:", error);
          userPreferences = { theme: "violet", clickSounds: true, language: "it" };
        }
      } else {
        userPreferences = { theme: "violet", clickSounds: true, language: "it" };
      }
      applyPreferences();
    }
    const translationObserver = new MutationObserver(() => translatePage());
    translationObserver.observe(document.body, { childList: true, subtree: true });
    async function playClickSound() {
      if (!userPreferences.clickSounds) return;
      const AudioContextType = window.AudioContext || window.webkitAudioContext;
      if (!AudioContextType) return;
      try {
        clickAudioContext = !clickAudioContext || clickAudioContext.state === "closed"
          ? new AudioContextType()
          : clickAudioContext;
        if (clickAudioContext.state === "suspended") await clickAudioContext.resume();
        if (clickAudioContext.state !== "running") return;
      } catch (error) {
        console.error("Audio click non disponibile:", error);
        return;
      }
      const start = clickAudioContext.currentTime;
      const palette = themes[userPreferences.theme] || themes.violet;
      palette.notes.forEach((frequency, index) => {
        const oscillator = clickAudioContext.createOscillator();
        const gain = clickAudioContext.createGain();
        const noteStart = start + index * 0.055;
        oscillator.type = palette.wave;
        oscillator.frequency.setValueAtTime(frequency, noteStart);
        gain.gain.setValueAtTime(0.0001, noteStart);
        gain.gain.exponentialRampToValueAtTime(0.075, noteStart + 0.014);
        gain.gain.exponentialRampToValueAtTime(0.0001, noteStart + 0.22);
        oscillator.connect(gain);
        gain.connect(clickAudioContext.destination);
        oscillator.start(noteStart);
        oscillator.stop(noteStart + 0.23);
      });
    }
    function escapeHtml(value) {
      return String(value).replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
    }
    function playlistPlatform(value) {
      try {
        const url = new URL(value);
        if (url.protocol !== "https:") return null;
        if (url.hostname === "open.spotify.com" && /^\/playlist\/[A-Za-z0-9]+\/?$/.test(url.pathname)) return "Spotify";
        if (/^music\.amazon\.(com|it|de|fr|es|co\.uk|com\.[a-z]{2})$/.test(url.hostname) &&
            /^\/(user-playlists|playlists)\/[A-Za-z0-9_-]+\/?$/.test(url.pathname)) return "Amazon Music";
        if (["music.youtube.com", "youtube.com", "www.youtube.com"].includes(url.hostname) &&
            url.pathname === "/playlist" && url.searchParams.has("list")) return "YouTube Music";
      } catch (error) {
        return null;
      }
      return null;
    }
    function safeImageUrl(value) {
      try {
        const url = new URL(value);
        if (url.protocol === "https:" && !url.username && !url.password) return url.href;
      } catch (error) {
        return "";
      }
      return "";
    }
    function spotifySetStatus(message) {
      document.getElementById("spotify-status").textContent = message;
    }
    function updateProfileAvatar(hasAvatar, preset = "") {
      profileHasAvatar = hasAvatar;
      const initial = currentUsername.slice(0, 1).toUpperCase() || "?";
      document.getElementById("profile-avatar-initial").textContent = initial;
      document.getElementById("profile-image-initial").textContent = initial;
      const accountImage = document.getElementById("profile-avatar-image");
      const settingsImage = document.getElementById("profile-image-preview-img");
      accountImage.hidden = !hasAvatar;
      settingsImage.hidden = !hasAvatar;
      document.getElementById("remove-profile-image").hidden = !hasAvatar;
      document.querySelectorAll("[data-avatar-preset]").forEach(button => {
        button.setAttribute("aria-pressed", String(button.dataset.avatarPreset === preset));
      });
      if (hasAvatar) {
        const imageUrl = `/api/profile/avatar?v=${profileAvatarVersion}`;
        if (accountImage.getAttribute("src") !== imageUrl) accountImage.src = imageUrl;
        if (settingsImage.getAttribute("src") !== imageUrl) settingsImage.src = imageUrl;
      } else {
        accountImage.removeAttribute("src");
        settingsImage.removeAttribute("src");
      }
    }
    async function selectProfileAvatarPreset(preset) {
      const status = document.getElementById("profile-image-status");
      const buttons = [...document.querySelectorAll("[data-avatar-preset]")];
      buttons.forEach(button => { button.disabled = true; });
      status.textContent = translateText("Aggiornamento immagine profilo…");
      try {
        const result = await apiRequest("/api/profile/avatar", {
          method: "POST",
          body: JSON.stringify({ avatar_preset: preset })
        });
        profileAvatarVersion = Date.now();
        updateProfileAvatar(true, result.avatar_preset);
        status.textContent = translateText("Avatar predefinito aggiornato.");
      } catch (error) {
        status.textContent = error.message || translateText("Impossibile aggiornare l'immagine.");
      } finally {
        buttons.forEach(button => { button.disabled = false; });
      }
    }
    async function importProfileAvatar(file) {
      const status = document.getElementById("profile-image-status");
      const input = document.getElementById("profile-image-file");
      const allowedTypes = ["image/png", "image/jpeg", "image/webp"];
      if (!allowedTypes.includes(file.type) || file.size < 1 || file.size > 2 * 1024 * 1024) {
        status.textContent = translateText("Seleziona un'immagine PNG, JPG o WebP valida (massimo 2 MB).");
        input.value = "";
        return;
      }
      const submit = document.getElementById("remove-profile-image");
      input.disabled = true;
      submit.disabled = true;
      status.textContent = translateText("Importazione immagine in corso…");
      let objectUrl = "";
      try {
        objectUrl = URL.createObjectURL(file);
        const preview = new Image();
        preview.src = objectUrl;
        await preview.decode();
        const dataUrl = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.addEventListener("load", () => resolve(reader.result), { once: true });
          reader.addEventListener("error", () => reject(new Error("Impossibile leggere il file immagine.")), { once: true });
          reader.readAsDataURL(file);
        });
        const encodedImage = String(dataUrl).split(",", 2)[1];
        await apiRequest("/api/profile/avatar", {
          method: "POST",
          body: JSON.stringify({ mime_type: file.type, image: encodedImage })
        });
        profileAvatarVersion = Date.now();
        updateProfileAvatar(true);
        status.textContent = translateText("Immagine profilo aggiornata.");
      } catch (error) {
        status.textContent = error.message || translateText("Impossibile importare l'immagine.");
      } finally {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        input.value = "";
        input.disabled = false;
        submit.disabled = false;
      }
    }
    async function removeProfileAvatar() {
      const status = document.getElementById("profile-image-status");
      const button = document.getElementById("remove-profile-image");
      button.disabled = true;
      try {
        await apiRequest("/api/profile/avatar", {
          method: "POST",
          body: JSON.stringify({ remove: true })
        });
        profileAvatarVersion = Date.now();
        updateProfileAvatar(false);
        status.textContent = translateText("Immagine profilo rimossa.");
      } catch (error) {
        status.textContent = error.message;
      } finally {
        button.disabled = false;
      }
    }
    function setVinylStatus(message) {
      const status = document.getElementById("vinyl-status");
      if (status) status.textContent = translateText(message);
    }
    function updateVinylControls() {
      const button = document.getElementById("vinyl-play");
      const disc = document.getElementById("vinyl-disc");
      if (!button || !disc) return;
      const playing = Boolean(vinylAudio && !vinylAudio.paused);
      button.disabled = !vinylPreviewReady;
      button.setAttribute("aria-label", translateText(playing ? "Metti in pausa" : "Riproduci anteprima"));
      disc.classList.toggle("is-playing", playing);
    }
    function normalizeTrackText(value) {
      return String(value || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "")
        .toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
    }
    function clearVinylPreview() {
      vinylPreviewGeneration += 1;
      if (vinylAudio) vinylAudio.pause();
      vinylAudio = null;
      vinylPreviewKey = "";
      vinylPreviewReady = false;
    }
    async function prepareVinylPreview(track, key) {
      clearVinylPreview();
      vinylPreviewKey = key;
      const generation = vinylPreviewGeneration;
      setVinylStatus("Ricerca dell'anteprima…");
      try {
        const query = new URLSearchParams({ q: `${track.title} ${track.artist}` });
        const result = await apiRequest(`/api/tracks/search?${query}`);
        if (generation !== vinylPreviewGeneration) return;
        const title = normalizeTrackText(track.title);
        const artist = normalizeTrackText(track.artist.split(",")[0]);
        const match = result.items.find(item => {
          const candidateTitle = normalizeTrackText(item.title);
          const candidateArtist = normalizeTrackText(item.artist);
          return item.preview_url && candidateTitle === title &&
            (candidateArtist.includes(artist) || artist.includes(candidateArtist));
        });
        if (!match) {
          setVinylStatus("Nessuna anteprima disponibile per questo brano.");
          return;
        }
        const audio = new Audio(match.preview_url);
        audio.preload = "auto";
        audio.addEventListener("canplay", () => {
          if (generation !== vinylPreviewGeneration) return;
          vinylAudio = audio;
          vinylPreviewReady = true;
          setVinylStatus("Anteprima pronta · circa 30 secondi");
          updateVinylControls();
        }, { once: true });
        audio.addEventListener("error", () => {
          if (generation !== vinylPreviewGeneration) return;
          vinylPreviewReady = false;
          setVinylStatus("Anteprima non riproducibile in questo browser.");
          updateVinylControls();
        }, { once: true });
        audio.addEventListener("ended", () => {
          setVinylStatus("Anteprima pronta · circa 30 secondi");
          updateVinylControls();
        });
        audio.addEventListener("play", updateVinylControls);
        audio.addEventListener("pause", updateVinylControls);
        audio.load();
      } catch (error) {
        if (generation !== vinylPreviewGeneration) return;
        setVinylStatus(error.message);
      }
    }
    function renderVinyl(track) {
      latestSpotifyTrack = track;
      const container = document.getElementById("latest-track-vinyl");
      const key = track ? `${track.track_id}:${track.createdAt}` : "";
      if (!track) clearVinylPreview();
      if (key && key !== vinylPreviewKey) void prepareVinylPreview(track, key);
      const playing = Boolean(vinylAudio && !vinylAudio.paused && key === vinylPreviewKey);
      const status = key === vinylPreviewKey && vinylPreviewReady
        ? translateText("Anteprima pronta · circa 30 secondi")
        : track ? translateText("Ricerca dell'anteprima…") : translateText("Collega Spotify per mostrare l'ultimo brano.");
      container.innerHTML = `<section class="vinyl-player" aria-label="${escapeHtml(translateText("Ultimo brano ascoltato"))}">
        <span class="vinyl-player-heading">${escapeHtml(translateText("Ultimo brano ascoltato"))}</span>
        <button class="vinyl-play" id="vinyl-play" type="button" aria-label="${escapeHtml(translateText(playing ? "Metti in pausa" : "Riproduci anteprima"))}" ${!track || !vinylPreviewReady ? "disabled" : ""}>
          <span class="vinyl-disc ${track?.artwork ? "has-art" : ""} ${playing ? "is-playing" : ""}" id="vinyl-disc">${track?.artwork ? `<img src="${escapeHtml(track.artwork)}" alt="" referrerpolicy="no-referrer">` : ""}</span>
        </button>
        <span class="vinyl-track-title">${escapeHtml(track?.title || "—")}</span>
        <span class="vinyl-track-artist">${escapeHtml(track?.artist || translateText("Anteprima breve del catalogo"))}</span>
        <span class="vinyl-status" id="vinyl-status" role="status" aria-live="polite">${escapeHtml(status)}</span>
      </section>`;
      if (key && key === vinylPreviewKey) updateVinylControls();
    }
    function toggleVinylPlayback() {
      if (!vinylPreviewReady || !vinylAudio) return;
      if (!vinylAudio.paused) {
        vinylAudio.pause();
        return;
      }
      void vinylAudio.play().catch(() => {
        setVinylStatus("Anteprima non riproducibile in questo browser.");
        updateVinylControls();
      });
    }
    async function apiRequest(path, options = {}) {
      const response = await fetch(path, {
        ...options,
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", ...(options.headers || {}) }
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || `Richiesta non riuscita (HTTP ${response.status}).`);
      return result;
    }
    function spotifyUpdateControls() {
      document.getElementById("spotify-connect").disabled = spotifyConnected;
      document.getElementById("spotify-sync").disabled = !spotifyConnected || spotifySyncInProgress;
      document.getElementById("spotify-disconnect").hidden = !spotifyConnected;
    }
    async function syncSpotifyRecent() {
      if (spotifySyncInProgress || !spotifyConnected) return;
      spotifySyncInProgress = true;
      spotifyUpdateControls();
      try {
        const result = await apiRequest("/api/spotify/sync", { method: "POST", body: "{}" });
        await refreshAccountData();
        spotifySetStatus(result.inserted
          ? `Importati ${result.inserted} nuovi ascolti Spotify.`
          : "Spotify aggiornato: nessun nuovo ascolto recente.");
      } catch (error) {
        spotifySetStatus(error.message);
      } finally {
        spotifySyncInProgress = false;
        spotifyUpdateControls();
      }
    }
    async function refreshAccountData() {
      const [session, history, groups] = await Promise.all([
        apiRequest("/api/session"),
        apiRequest("/api/history?limit=1000"),
        apiRequest("/api/groups")
      ]);
      if (!session.authenticated) throw new Error("La sessione è scaduta. Accedi di nuovo.");
      appRatingSummary = session.app_rating || { average: null, count: 0, my_rating: null };
      updateProfileAvatar(Boolean(session.has_avatar), session.avatar_preset || "");
      spotifyConnected = Boolean(session.spotify?.connected);
      spotifyDisplayName = session.spotify?.display_name || "";
      serverListens = history.items.map(item => ({ ...item, person: currentUsername }));
      serverGroups = groups.groups.map(group => ({
        ...group,
        people: group.members.map(member => member.username),
        listenCount: group.listen_count,
        topTracks: group.tracks.slice(0, 3).map(track => ({ ...track, count: track.listen_count })),
        imageUrl: group.image_url,
        isOwner: group.is_owner
      }));
      myRatingAverage = groups.my_rating_average;
      myRatingCount = groups.my_rating_count;
      document.getElementById("spotify-chip-status").textContent =
        spotifyConnected ? spotifyDisplayName || translateText("Collegato") : translateText("Non collegato");
      spotifySetStatus(spotifyConnected
        ? `${translateText("Spotify collegato come ")}${spotifyDisplayName || translateText("Collegato")} · ${translateText("ultimo controllo: ")}${session.spotify.last_sync_at || translateText("in attesa")}${session.spotify.sync_error ? ` · ${session.spotify.sync_error}` : ""}`
        : translateText("Collega Spotify per registrare automaticamente gli ascolti recenti disponibili."));
      spotifyUpdateControls();
      render();
    }
    function connectSpotify() {
      window.location.assign("/auth/spotify/start");
    }
    function showSpotifyOAuthResult() {
      const url = new URL(window.location.href);
      const result = url.searchParams.get("spotify");
      if (!result) return;

      const detail = url.searchParams.get("message");
      url.searchParams.delete("spotify");
      url.searchParams.delete("message");
      history.replaceState(null, "", url.pathname + url.search + url.hash);

      if (result === "connected") {
        if (currentUsername) showToast(translateText("Account Spotify collegato."));
        else document.getElementById("login-status").textContent =
          translateText("Spotify è collegato. Accedi con il tuo account Risonanze per vedere la cronologia.");
        return;
      }

      const message = result === "denied"
        ? translateText("Autorizzazione Spotify annullata.")
        : `${translateText("Collegamento Spotify non riuscito: ")}${detail || translateText("Spotify non ha completato il collegamento.")}`;
      if (currentUsername) {
        spotifySetStatus(message);
        showToast(message);
      } else {
        document.getElementById("login-status").textContent = message;
      }
    }
    function updateListeningPlatform() {
      const ua = navigator.userAgent;
      const isIOS = /iPhone|iPad|iPod/i.test(ua) || (/Macintosh/i.test(ua) && navigator.maxTouchPoints > 1);
      let platform = "dispositivo non identificato";
      let icon = "◉";
      if (isIOS) { platform = "iPhone / iPad (iOS)"; icon = "◉"; }
      else if (/Android/i.test(ua)) { platform = "Android"; icon = "◈"; }
      else if (/Windows/i.test(ua)) { platform = "Windows"; icon = "⊞"; }
      else if (/Macintosh|Mac OS X/i.test(ua)) { platform = "macOS"; icon = "⌘"; }
      else if (/Linux/i.test(ua)) { platform = "Linux"; icon = "🐧"; }
      document.getElementById("device-symbol").textContent = icon;
      document.getElementById("listening-platform").textContent = `Stai usando Risonanze da: ${platform}`;
    }
    async function enterApp(username) {
      currentUsername = username;
      localStorage.setItem(usernameKey, username);
      data = loadUserData(username);
      if (data.groups.length) {
        await apiRequest("/api/groups/import", {
          method: "POST",
          body: JSON.stringify({ groups: data.groups })
        });
        data.groups = [];
        save();
      }
      loadPreferences(username);
      document.getElementById("login-screen").hidden = true;
      document.getElementById("app-shell").hidden = false;
      updateListeningPlatform();
      await refreshAccountData();
      await joinGroupFromUrl();
    }
    async function restoreSession() {
      try {
        const session = await apiRequest("/api/session");
        if (session.authenticated) await enterApp(session.username);
      } catch (error) {
        document.getElementById("login-status").textContent = error.message;
      }
      showSpotifyOAuthResult();
    }
    function podiumMarkup(tracks) {
      if (!tracks.length) return "";
      const ranked = tracks.slice(0, 3).map((item, index) => ({ item, rank: index + 1 }));
      if (ranked.length > 1) [ranked[0], ranked[1]] = [ranked[1], ranked[0]];
      return `<div class="podium" aria-label="Podio dei brani più ascoltati">${ranked.map(({ item, rank }) => `
        <div class="podium-item"><div class="podium-rank">${rank}° posto</div>
          <div class="podium-art">${item.artwork ? `<img src="${escapeHtml(item.artwork)}" alt="Copertina di ${escapeHtml(item.title)}" loading="lazy" referrerpolicy="no-referrer">` : "♫"}</div>
          <div class="podium-title">${escapeHtml(item.title)}</div><div class="podium-artist">${escapeHtml(item.artist)}</div>
          <div class="podium-count">${item.count} ${item.count === 1 ? "ascolto" : "ascolti"}</div></div>`).join("")}</div>`;
    }
    function groupMembersMarkup(members) {
      return `<div class="group-members" aria-label="Membri del gruppo">${members.map(member => `
        <div class="group-member" title="${escapeHtml(member.username)}">
          <span class="group-member-avatar">${member.has_avatar
            ? `<img src="${escapeHtml(member.avatar_url)}" alt="" loading="lazy">`
            : escapeHtml(member.username.slice(0, 1).toUpperCase())}</span>
          <span>${escapeHtml(member.username)}</span>
        </div>`).join("")}</div>`;
    }
    function showToast(message) {
      const toast = document.getElementById("toast");
      toast.textContent = message;
      toast.classList.add("show");
      window.setTimeout(() => toast.classList.remove("show"), 2400);
    }
    async function joinGroupFromUrl() {
      const url = new URL(window.location.href);
      const code = url.searchParams.get("join");
      if (!code) return;
      url.searchParams.delete("join");
      history.replaceState(null, "", url.pathname + url.search + url.hash);
      try {
        await apiRequest("/api/groups/join", { method: "POST", body: JSON.stringify({ code }) });
        await refreshAccountData();
        showToast("Sei entrato nel gruppo.");
      } catch (error) {
        showToast(error.message);
      }
    }
    function openModal(id) {
      const modal = document.getElementById(id);
      if (id === "manual-listen-modal") {
        manualTrackResults = [];
        selectedManualTrack = null;
        document.getElementById("manual-track-search").value = "";
        document.getElementById("manual-track-results").replaceChildren();
        document.getElementById("manual-search-status").textContent = "";
        document.getElementById("manual-track-selected").hidden = true;
        document.getElementById("manual-track-submit").disabled = true;
      }
      modal.classList.add("open");
      const firstInput = modal.querySelector("input, select");
      if (firstInput) firstInput.focus();
    }
    function closeModal(modal) { modal.classList.remove("open"); }
    function appRatingThankYouMessage(rating) {
      const messages = {
        1: "Grazie per avercelo detto. Ascolteremo il tuo feedback.",
        2: "Grazie per la sincerità: ci aiuti a trovare il ritmo giusto.",
        3: "Grazie per il tuo feedback: ogni nota ci aiuta a migliorare. 🎶",
        4: "Grazie, hai aggiunto un bel ritornello alla nostra musica. 💜",
        5: "Grazie! La tua stella fa brillare Risonanze. ✨"
      };
      return translateText(messages[rating] || "Grazie per ogni nota che aggiungi a Risonanze.");
    }
    function renderAppRating() {
      const stars = document.getElementById("app-rating-stars");
      if (!stars) return;
      const currentRating = Number(appRatingSummary.my_rating || 0);
      const visibleRating = currentRating || appRatingPreview;
      stars.classList.toggle("is-locked", Boolean(currentRating));
      stars.querySelectorAll("button[data-app-rating]").forEach(button => {
        const rating = Number(button.dataset.appRating);
        button.disabled = Boolean(currentRating) || appRatingSubmitting;
        button.classList.toggle("is-selected", rating <= visibleRating);
        button.setAttribute("aria-pressed", String(rating === currentRating));
      });

      const average = document.getElementById("app-rating-average");
      average.textContent = appRatingSummary.average === null
        ? "—"
        : `${Number(appRatingSummary.average).toFixed(1)} / 5`;
      const count = Number(appRatingSummary.count || 0);
      document.getElementById("app-rating-count").textContent = count
        ? `${count} ${translateText(count === 1 ? "valutazione" : "valutazioni")}`
        : translateText("Ancora nessuna valutazione. Potresti essere la prima nota!");
      document.getElementById("app-rating-message").textContent = currentRating
        ? appRatingThankYouMessage(currentRating)
        : translateText("Grazie per ogni nota che aggiungi a Risonanze.");
      document.getElementById("app-rating-guidance").textContent = currentRating
        ? translateText("La tua stella è arrivata: grazie per aver valutato Risonanze!")
        : translateText("Scegli una stella: il tuo voto resterà per sempre.");
    }
    async function submitAppRating(rating) {
      if (appRatingSummary.my_rating || appRatingSubmitting) return;
      appRatingSubmitting = true;
      appRatingPreview = rating;
      renderAppRating();
      try {
        appRatingSummary = await apiRequest("/api/app-rating", {
          method: "POST",
          body: JSON.stringify({ rating })
        });
        appRatingPreview = 0;
        renderAppRating();
        showToast(appRatingThankYouMessage(rating));
      } catch (error) {
        appRatingPreview = 0;
        showToast(translateText(error.message));
      } finally {
        appRatingSubmitting = false;
        renderAppRating();
      }
    }
    function render() {
      renderAppRating();
      const visibleListens = [...serverListens]
        .sort((a, b) => (b.createdAt || "").localeCompare(a.createdAt || ""));
      const totals = new Map();
      visibleListens.forEach(item => {
        const key = item.title + "\u0000" + item.artist;
        const existing = totals.get(key) || { title: item.title, artist: item.artist, count: 0, year: item.year || null };
        existing.count += 1;
        if (!existing.year && item.year) existing.year = item.year;
        totals.set(key, existing);
      });
      const personalListens = visibleListens.filter(item => item.person === currentUsername);
      const lastSpotifyTrack = personalListens
        .filter(item => item.provider === "spotify")
        .sort((a, b) => (b.createdAt || "").localeCompare(a.createdAt || ""))[0] || null;
      const personalTotals = new Map();
      personalListens.forEach(item => {
        const key = item.title + "\u0000" + item.artist;
        const existing = personalTotals.get(key) || { title: item.title, artist: item.artist, count: 0, year: item.year || null, artwork: item.artwork || "" };
        existing.count += 1;
        if (!existing.year && item.year) existing.year = item.year;
        if (!existing.artwork && item.artwork) existing.artwork = item.artwork;
        personalTotals.set(key, existing);
      });
      const top = [...personalTotals.values()].sort((a, b) => b.count - a.count || a.title.localeCompare(b.title)).slice(0, 5);
      const groupStats = serverGroups.map(group => ({
        ...group,
        imageUrl: safeImageUrl(group.imageUrl || ""),
        tracks: group.tracks || []
      }));
      const featuredGroup = [...groupStats].sort((a, b) => b.listenCount - a.listenCount || a.name.localeCompare(b.name))[0];
      const years = personalListens.map(item => Number(item.year)).filter(year => Number.isInteger(year) && year >= 1900 && year <= new Date().getFullYear()).sort((a, b) => a - b);
      const medianYear = years.length
        ? years.length % 2 ? years[Math.floor(years.length / 2)] : Math.round((years[years.length / 2 - 1] + years[years.length / 2]) / 2)
        : null;
      document.getElementById("profile-username").textContent = currentUsername;
      document.getElementById("sidebar-username").textContent = currentUsername;
      document.getElementById("sidebar-summary").textContent = serverGroups.length
        ? `${serverGroups.length} ${serverGroups.length === 1 ? "gruppo" : "gruppi"} · ${personalListens.length} ascolti`
        : "Ancora nessun gruppo";
      document.getElementById("stat-listens").textContent = personalListens.length;
      document.getElementById("stat-artists").textContent = new Set(personalListens.map(item => item.artist)).size;
      document.getElementById("stat-age").textContent = medianYear ? `~${new Date().getFullYear() - medianYear} anni` : "—";
      document.getElementById("stat-age-note").textContent = medianYear
        ? `anno mediano dei brani ascoltati (${medianYear}), da tutte le cronologie importate`
        : "nessun anno di uscita disponibile negli ascolti importati";
      document.getElementById("stat-my-rating-average").textContent =
        myRatingAverage === null ? "—" : `${Number(myRatingAverage).toFixed(1)} / 10`;
      document.getElementById("stat-my-rating-count").textContent =
        `${myRatingCount} ${myRatingCount === 1 ? "voto dato" : "voti dati"}`;
      renderVinyl(lastSpotifyTrack);
      document.getElementById("top-tracks").innerHTML = top.length ? top.map((item, index) => `
        <div class="track"><span class="rank">${String(index + 1).padStart(2, "0")}</span><div class="cover">${item.artwork ? `<img src="${escapeHtml(item.artwork)}" alt="" loading="lazy" referrerpolicy="no-referrer" style="width:100%;height:100%;object-fit:cover">` : "♫"}</div>
        <div><div class="track-title">${escapeHtml(item.title)}</div><div class="track-artist">${escapeHtml(item.artist)}${item.year ? ` · ${item.year}` : ""}</div></div>
        <div class="plays"><strong>${item.count} ${item.count === 1 ? "ascolto" : "ascolti"}</strong><span>tuo</span></div></div>`).join("")         : '<div class="empty">Collega Spotify per importare gli ascolti recenti disponibili.</div>';
      document.getElementById("personal-podium").innerHTML = podiumMarkup(top);
      document.getElementById("home-featured-group").innerHTML = featuredGroup
        ? `<section class="group-hero">${featuredGroup.imageUrl ? `<img src="${escapeHtml(featuredGroup.imageUrl)}" alt="" referrerpolicy="no-referrer">` : ""}
          <div class="group-hero-content"><div class="eyebrow">Il gruppo con più ascolti</div><h2>${escapeHtml(featuredGroup.name)}</h2>
          <div class="small-note">${featuredGroup.listenCount} ${featuredGroup.listenCount === 1 ? "ascolto" : "ascolti"} · ${featuredGroup.topTracks.length ? `brano più ascoltato: ${escapeHtml(featuredGroup.topTracks[0].title)} — ${escapeHtml(featuredGroup.topTracks[0].artist)}` : "aggiungi ascolti per scoprire il vostro preferito"}</div></div></section>`
        : "";
      document.getElementById("my-tracks").innerHTML = personalListens.length
        ? [...personalListens].sort((a, b) => (b.createdAt || "").localeCompare(a.createdAt || "")).slice(0, 12).map(item => `
          <div class="track"><span class="rank">♫</span><div class="cover">${item.artwork ? `<img src="${escapeHtml(item.artwork)}" alt="" loading="lazy" referrerpolicy="no-referrer" style="width:100%;height:100%;object-fit:cover">` : "♪"}</div>
          <div><div class="track-title">${escapeHtml(item.title)}</div><div class="track-artist">${escapeHtml(item.artist)} · ${escapeHtml(item.platform)}${item.year ? ` · ${item.year}` : ""}</div></div>
          <div class="plays"><strong>${escapeHtml(item.at)}</strong><span>${escapeHtml(item.person)}</span></div></div>`).join("")
        : '<div class="empty">Non hai ancora brani nella cronologia. Aggiungili manualmente o collega Spotify.</div>';
      document.getElementById("activity-list").innerHTML = visibleListens.slice(0, 4).map(item => `
        <div class="activity-line">        <div class="activity-avatar">${escapeHtml(item.person.slice(0, 1).toUpperCase())}</div><div class="activity-text"><strong>${escapeHtml(item.person)}</strong> ha ascoltato <strong>${escapeHtml(item.title)}</strong><span class="activity-time">${escapeHtml(item.at)} · ${escapeHtml(item.artist)}</span></div></div>`).join("") || '<div class="empty">Gli ascolti importati appariranno qui.</div>';
      const groupHtml = groupStats.map(group => `<div class="group-row"><div class="group-art">♫</div><div class="group-meta"><strong>${escapeHtml(group.name)}</strong><span>${group.people.length} ${group.people.length === 1 ? "persona" : "persone"} · ${group.listenCount} ${group.listenCount === 1 ? "ascolto" : "ascolti"}</span></div><span class="group-arrow">↗</span></div>`).join("");
      document.getElementById("group-preview").innerHTML = groupHtml || '<div class="empty">Crea il tuo primo gruppo.</div>';
      const groupCards = groupStats.map(group => `<article class="card">
        <div class="group-cover">${group.imageUrl ? `<img src="${escapeHtml(group.imageUrl)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ""}
          <span>${escapeHtml(group.name)}</span></div>
        <div class="section-head"><span class="small-note">${group.people.length} ${group.people.length === 1 ? "membro" : "membri"}</span><span class="small-note">${group.listenCount} ${group.listenCount === 1 ? "ascolto" : "ascolti"}</span></div>
        ${groupMembersMarkup(group.members)}
        ${podiumMarkup(group.topTracks)}
        <div class="section-head" style="margin-top:14px"><div><h2>Tier list</h2><span class="small-note">Ordine per media dei voti · da 1 a 10</span></div></div>
        <div class="tier-list">${group.tracks.map((item, i) => `<div class="tier-track"><span class="tier-score">${i + 1}</span><div class="cover">${item.artwork ? `<img src="${escapeHtml(item.artwork)}" alt="" loading="lazy" referrerpolicy="no-referrer" style="width:100%;height:100%;object-fit:cover">` : "♫"}</div><div><div class="track-title">${escapeHtml(item.title)}</div><div class="track-artist">${escapeHtml(item.artist)} · ${item.listen_count} ${item.listen_count === 1 ? "ascolto" : "ascolti"}</div></div><div class="tier-rating"><strong>${item.average_rating === null ? "Ancora senza voti" : `${Number(item.average_rating).toFixed(1)} / 10 · ${item.rating_count} ${item.rating_count === 1 ? "voto" : "voti"}`}</strong><select aria-label="Vota ${escapeHtml(item.title)}" data-group-vote="${group.id}" data-provider="${escapeHtml(item.provider)}" data-track-id="${escapeHtml(item.track_id)}" data-played-at="${escapeHtml(item.played_at)}"><option value="">Il tuo voto</option>${Array.from({ length: 10 }, (_, score) => score + 1).map(score => `<option value="${score}" ${Number(item.my_rating) === score ? "selected" : ""}>${score} / 10</option>`).join("")}</select></div></div>`).join("") || '<div class="empty">I brani importati dai membri appariranno qui.</div>'}</div>
        <div class="group-actions">
          <button class="secondary invite-button" data-group-id="${group.id}">Invita una persona</button>
          <button class="quiet leave-group-button" data-group-id="${group.id}">Esci dal gruppo</button>
        </div></article>`).join("");
      const addGroupCard = `<article class="card add-group-card"><div><div class="add-group-icon">＋</div><h2>Aggiungi gruppo</h2><p class="small-note">Crea uno spazio per condividere la musica.</p><button class="primary" data-modal="group-modal">＋ Aggiungi gruppo</button></div></article>`;
      document.getElementById("all-groups").innerHTML = groupCards + addGroupCard;
      const playlistHtml = data.playlists.map(item => {
        const platform = item.sourceUrl && playlistPlatform(item.sourceUrl);
        const source = platform ? `<a class="provider-link" href="${escapeHtml(item.sourceUrl)}" target="_blank" rel="noopener noreferrer">Apri su ${platform} ↗</a>` : "";
        const details = platform ? `${escapeHtml(item.group)} · link ${platform}` : `${escapeHtml(item.group)} · ${item.count} brani`;
        return `<div class="playlist"><div class="playlist-art">${escapeHtml(item.icon || "♫")}</div><div style="min-width:0;flex:1"><strong>${escapeHtml(item.name)}</strong><span>${details}</span>${source}</div></div>`;
      }).join("");
      document.getElementById("playlist-preview").innerHTML = playlistHtml || '<div class="empty">Aggiungi il link della tua prima playlist.</div>';
      document.getElementById("all-playlists").innerHTML = data.playlists.map(item => {
        const platform = item.sourceUrl && playlistPlatform(item.sourceUrl);
        const details = platform
          ? `<p class="small-note">Collegamento ${platform} · i brani si aprono nell'app musicale</p><a class="secondary" href="${escapeHtml(item.sourceUrl)}" target="_blank" rel="noopener noreferrer" style="display:inline-block;text-decoration:none;margin-top:8px">Apri playlist ↗</a>`
          : `<span class="small-note">${item.count} brani · salvata in questo browser</span>`;
        return `<article class="card"><div class="playlist-art" style="width:58px;height:58px;font-size:25px;margin-bottom:16px">${escapeHtml(item.icon || "♫")}</div><h2>${escapeHtml(item.name)}</h2><p class="small-note">${escapeHtml(item.group)}</p>${details}</article>`;
      }).join("") || '<div class="card empty">Aggiungi il link della tua prima playlist.</div>';
      const groupSelect = document.getElementById("playlist-group");
      groupSelect.innerHTML = serverGroups.map(group => `<option>${escapeHtml(group.name)}</option>`).join("");
      document.getElementById("import-playlist-group").innerHTML = groupSelect.innerHTML;
    }
    document.addEventListener("click", event => {
      const control = event.target.closest("button, a, input[type=checkbox], input[type=radio]");
      if (control && !control.matches("[data-theme], #click-sounds-enabled")) void playClickSound();
    });
    document.addEventListener("click", event => {
      const target = event.target.closest("button");
      if (!target) return;
      if (target.hasAttribute("data-app-rating")) {
        void submitAppRating(Number(target.dataset.appRating));
      }
      if (target.hasAttribute("data-logout")) {
        void apiRequest("/api/logout", { method: "POST", body: "{}" }).finally(() => {
          currentUsername = "";
          serverListens = [];
          serverGroups = [];
          myRatingAverage = null;
          myRatingCount = 0;
          appRatingSummary = { average: null, count: 0, my_rating: null };
          appRatingPreview = 0;
          spotifyConnected = false;
          document.getElementById("app-shell").hidden = true;
          document.getElementById("login-screen").hidden = false;
          document.getElementById("login-username").focus();
        });
      }
      if (target.id === "spotify-connect") void connectSpotify();
      if (target.id === "vinyl-play") toggleVinylPlayback();
      if (target.id === "spotify-sync") void syncSpotifyRecent();
      if (target.id === "spotify-disconnect") {
        void apiRequest("/api/spotify/disconnect", { method: "POST", body: "{}" })
          .then(refreshAccountData)
          .catch(error => spotifySetStatus(error.message));
      }
      if (target.id === "forgot-password") {
        const status = document.getElementById("login-status");
        status.classList.add("info");
        status.textContent = translateText("Per reimpostare la password, contatta un amministratore.");
      }
      if (target.id === "remove-profile-image") void removeProfileAvatar();
      if (target.id === "toggle-auth-mode") {
        authMode = authMode === "login" ? "register" : "login";
        document.querySelector("#login-form button[type=submit]").textContent = authMode === "login" ? "Accedi" : "Crea account";
        target.textContent = authMode === "login" ? "Crea un account nuovo" : "Hai già un account? Accedi";
        document.getElementById("login-password").autocomplete = authMode === "login" ? "current-password" : "new-password";
        document.querySelector(".login-card h1").textContent = authMode === "login" ? "Accedi al tuo spazio musicale" : "Crea il tuo account";
        document.getElementById("login-status").textContent = "";
        document.getElementById("login-status").classList.remove("info");
      }
      if (target.dataset.theme && Object.hasOwn(themes, target.dataset.theme)) {
        userPreferences.theme = target.dataset.theme;
        applyPreferences();
        savePreferences();
        void playClickSound();
      }
      if (target.dataset.modal) {
        if (["playlist-modal", "import-playlist-modal"].includes(target.dataset.modal) && serverGroups.length === 0) {
          showToast("Prima crea un gruppo.");
          return;
        }
        openModal(target.dataset.modal);
      }
      if (target.classList.contains("close")) closeModal(target.closest(".modal-backdrop"));
      if (target.dataset.page) {
        document.querySelectorAll(".page-view").forEach(page => page.classList.remove("active"));
        document.querySelectorAll(".nav button").forEach(button => button.classList.toggle("active", button.dataset.page === target.dataset.page));
        document.getElementById("page-" + target.dataset.page).classList.add("active");
      }
      if (target.classList.contains("invite-button")) {
        void (async () => {
          target.disabled = true;
          try {
            const result = await apiRequest(`/api/groups/${target.dataset.groupId}/invite`, {
              method: "POST",
              body: "{}"
            });
            const inviteUrl = new URL(window.location.href);
            inviteUrl.search = "";
            inviteUrl.hash = "";
            inviteUrl.searchParams.set("join", result.code);
            if (navigator.clipboard && window.isSecureContext) {
              await navigator.clipboard.writeText(inviteUrl.href);
              showToast("Link d'invito copiato: condividilo con la persona.");
            } else {
              window.prompt("Copia e condividi questo link d'invito:", inviteUrl.href);
            }
          } catch (error) {
            showToast(error.message);
          } finally {
            target.disabled = false;
          }
        })();
      }
      if (target.classList.contains("leave-group-button")) {
        const group = serverGroups.find(item => String(item.id) === target.dataset.groupId);
        const message = group?.isOwner
          ? "Vuoi uscire da questo gruppo? Se sei il proprietario, la proprietà passerà al membro che è nel gruppo da più tempo. Se sei l'ultimo membro, il gruppo verrà eliminato."
          : "Vuoi uscire da questo gruppo? I tuoi voti nel gruppo verranno rimossi.";
        if (!window.confirm(translateText(message))) return;
        void (async () => {
          target.disabled = true;
          try {
            const result = await apiRequest(`/api/groups/${target.dataset.groupId}/leave`, {
              method: "POST",
              body: "{}"
            });
            await refreshAccountData();
            const message = result.group_deleted
              ? "Sei uscito e il gruppo è stato eliminato perché eri l'ultimo membro."
              : result.owner_transferred
                ? "Sei uscito: la proprietà del gruppo è stata trasferita."
                : "Hai lasciato il gruppo.";
            showToast(translateText(message));
          } catch (error) {
            showToast(translateText(error.message));
          } finally {
            target.disabled = false;
          }
        })();
      }
    });
    const appRatingStars = document.getElementById("app-rating-stars");
    appRatingStars.addEventListener("pointerover", event => {
      if (appRatingSummary.my_rating || appRatingSubmitting) return;
      const star = event.target.closest("button[data-app-rating]");
      if (!star) return;
      appRatingPreview = Number(star.dataset.appRating);
      renderAppRating();
    });
    appRatingStars.addEventListener("pointerleave", () => {
      appRatingPreview = 0;
      renderAppRating();
    });
    document.addEventListener("change", event => {
      const select = event.target.closest("select[data-group-vote]");
      if (!select || !select.value) return;
      const groupId = select.dataset.groupVote;
      select.disabled = true;
      void apiRequest(`/api/groups/${groupId}/votes`, {
        method: "POST",
        body: JSON.stringify({
          provider: select.dataset.provider,
          track_id: select.dataset.trackId,
          played_at: select.dataset.playedAt,
          rating: Number(select.value)
        })
      }).then(refreshAccountData).then(() => showToast("Voto salvato nel gruppo."))
        .catch(error => {
          showToast(error.message);
          void refreshAccountData().catch(refreshError => showToast(refreshError.message));
        })
        .finally(() => { select.disabled = false; });
    });
    document.getElementById("login-form").addEventListener("submit", async event => {
      event.preventDefault();
      const status = document.getElementById("login-status");
      const password = document.getElementById("login-password");
      status.textContent = "";
      status.classList.remove("info");
      try {
        const result = await apiRequest(`/api/auth/${authMode}`, {
          method: "POST",
          body: JSON.stringify({
            username: document.getElementById("login-username").value.trim(),
            password: password.value
          })
        });
        password.value = "";
        await enterApp(result.username);
      } catch (error) {
        status.textContent = error.message;
      } finally {
        password.value = "";
      }
    });
    document.getElementById("profile-image-file").addEventListener("change", event => {
      const file = event.currentTarget.files?.[0];
      if (file) void importProfileAvatar(file);
    });
    document.querySelectorAll("[data-avatar-preset]").forEach(button => {
      button.addEventListener("click", () => void selectProfileAvatarPreset(button.dataset.avatarPreset));
    });
    document.getElementById("click-sounds-enabled").addEventListener("change", event => {
      userPreferences.clickSounds = event.currentTarget.checked;
      savePreferences();
      void playClickSound();
    });
    document.getElementById("language-select").addEventListener("change", event => {
      userPreferences.language = event.currentTarget.value === "en" ? "en" : "it";
      savePreferences();
      translatePage();
    });
    document.querySelectorAll(".modal-backdrop").forEach(backdrop => backdrop.addEventListener("click", event => {
      if (event.target === backdrop) closeModal(backdrop);
    }));
    document.addEventListener("keydown", event => {
      if (event.key === "Escape") document.querySelectorAll(".modal-backdrop.open").forEach(closeModal);
    });
    document.getElementById("group-form").addEventListener("submit", async event => {
      event.preventDefault();
      const name = document.getElementById("group-name").value.trim();
      const submit = event.currentTarget.querySelector('button[type="submit"]');
      submit.disabled = true;
      try {
        await apiRequest("/api/groups", {
          method: "POST",
          body: JSON.stringify({ name })
        });
        await refreshAccountData();
        event.target.reset();
        closeModal(document.getElementById("group-modal"));
        showToast("Gruppo creato. Ora puoi invitare altri membri.");
      } catch (error) {
        showToast(error.message);
      } finally {
        submit.disabled = false;
      }
    });
    async function searchManualTracks() {
      const query = document.getElementById("manual-track-search").value.trim();
      const status = document.getElementById("manual-search-status");
      const resultsElement = document.getElementById("manual-track-results");
      const searchButton = document.getElementById("manual-track-search-button");
      selectedManualTrack = null;
      manualTrackResults = [];
      document.getElementById("manual-track-selected").hidden = true;
      document.getElementById("manual-track-submit").disabled = true;
      resultsElement.replaceChildren();
      if (query.length < 2) {
        status.textContent = translateText("Cerca almeno 2 caratteri.");
        return;
      }
      searchButton.disabled = true;
      status.textContent = translateText("Ricerca in corso…");
      try {
        const result = await apiRequest(`/api/tracks/search?q=${encodeURIComponent(query)}`);
        manualTrackResults = result.items;
        if (!manualTrackResults.length) {
          status.textContent = translateText("Nessun brano trovato. Prova con un'altra ricerca.");
          return;
        }
        status.textContent = `${manualTrackResults.length}${translateText(" risultati · Catalogo musicale")}`;
        resultsElement.innerHTML = manualTrackResults.map((track, index) => `
          <button type="button" class="catalog-result" data-track-index="${index}" aria-label="${escapeHtml(translateText("Seleziona "))}${escapeHtml(track.title)}${escapeHtml(translateText(" di "))}${escapeHtml(track.artist)}">
            <img src="${escapeHtml(track.artwork)}" alt="" loading="lazy" referrerpolicy="no-referrer">
            <span><strong class="catalog-track-title">${escapeHtml(track.title)}</strong><span class="catalog-track-artist">${escapeHtml(track.artist)}${track.album ? ` · ${escapeHtml(track.album)}` : ""}${track.release_year ? ` · ${track.release_year}` : ""}</span></span>
          </button>`).join("");
      } catch (error) {
        status.textContent = translateText(error.message);
      } finally {
        searchButton.disabled = false;
      }
    }
    document.getElementById("manual-track-search-button").addEventListener("click", () => void searchManualTracks());
    document.getElementById("manual-track-search").addEventListener("keydown", event => {
      if (event.key === "Enter") {
        event.preventDefault();
        void searchManualTracks();
      }
    });
    document.getElementById("manual-track-results").addEventListener("click", event => {
      const resultButton = event.target.closest("[data-track-index]");
      if (!resultButton) return;
      selectedManualTrack = manualTrackResults[Number(resultButton.dataset.trackIndex)];
      if (!selectedManualTrack) return;
      const selectedElement = document.getElementById("manual-track-selected");
      selectedElement.innerHTML = `<img src="${escapeHtml(selectedManualTrack.artwork)}" alt="" loading="lazy" referrerpolicy="no-referrer"><span><strong class="catalog-track-title">${escapeHtml(selectedManualTrack.title)}</strong><span class="catalog-track-artist">${escapeHtml(selectedManualTrack.artist)}${selectedManualTrack.album ? ` · ${escapeHtml(selectedManualTrack.album)}` : ""}</span></span>`;
      selectedElement.hidden = false;
      document.getElementById("manual-track-submit").disabled = false;
      document.getElementById("manual-search-status").textContent = `${translateText("Selezionato:")} ${selectedManualTrack.title} · ${selectedManualTrack.artist}`;
    });
    document.getElementById("manual-listen-form").addEventListener("submit", async event => {
      event.preventDefault();
      const form = event.currentTarget;
      const submit = form.querySelector('button[type="submit"]');
      if (!selectedManualTrack) {
        document.getElementById("manual-search-status").textContent = "Seleziona un brano dai risultati.";
        return;
      }
      submit.disabled = true;
      try {
        const result = await apiRequest("/api/history/manual", {
          method: "POST",
          body: JSON.stringify({
            track_id: selectedManualTrack.track_id,
            title: selectedManualTrack.title,
            artist: selectedManualTrack.artist,
            artwork: selectedManualTrack.artwork,
            release_year: selectedManualTrack.release_year,
            played_at: document.getElementById("manual-track-played-at").value,
            album: selectedManualTrack.album,
            duration_ms: selectedManualTrack.duration_ms
          })
        });
        if (!result.inserted) {
          showToast("Questo ascolto è già presente nella cronologia.");
          return;
        }
        form.reset();
        manualTrackResults = [];
        selectedManualTrack = null;
        document.getElementById("manual-track-results").replaceChildren();
        document.getElementById("manual-track-selected").hidden = true;
        document.getElementById("manual-search-status").textContent = "";
        document.getElementById("manual-track-submit").disabled = true;
        closeModal(document.getElementById("manual-listen-modal"));
        await refreshAccountData();
        showToast("Brano aggiunto alla cronologia.");
      } catch (error) {
        showToast(error.message);
      } finally {
        submit.disabled = false;
      }
    });
    document.getElementById("join-group-form").addEventListener("submit", async event => {
      event.preventDefault();
      const codeInput = document.getElementById("join-group-code");
      const submit = event.currentTarget.querySelector('button[type="submit"]');
      submit.disabled = true;
      try {
        await apiRequest("/api/groups/join", {
          method: "POST",
          body: JSON.stringify({ code: codeInput.value.trim() })
        });
        codeInput.value = "";
        await refreshAccountData();
        showToast("Sei entrato nel gruppo.");
      } catch (error) {
        showToast(error.message);
      } finally {
        submit.disabled = false;
      }
    });
    document.getElementById("playlist-form").addEventListener("submit", event => {
      event.preventDefault();
      data.playlists.push({ name: document.getElementById("playlist-name").value.trim(), group: document.getElementById("playlist-group").value, count: 0, icon: "♫" });
      save();
      render();
      event.target.reset();
      closeModal(document.getElementById("playlist-modal"));
      showToast("Playlist creata.");
    });
    document.getElementById("import-playlist-form").addEventListener("submit", event => {
      event.preventDefault();
      const url = document.getElementById("import-playlist-url").value.trim();
      const platform = playlistPlatform(url);
      if (!platform) {
        showToast("Incolla un link https valido a una playlist supportata.");
        return;
      }
      data.playlists.unshift({
        name: document.getElementById("import-playlist-name").value.trim(),
        group: document.getElementById("import-playlist-group").value,
        sourceUrl: new URL(url).href,
        platform,
        icon: "↗"
      });
      save();
      render();
      event.target.reset();
      closeModal(document.getElementById("import-playlist-modal"));
      showToast("Link della playlist aggiunto al gruppo.");
    });
    sessionStorage.removeItem("risonanze-spotify-session");
    sessionStorage.removeItem("risonanze-spotify-verifier");
    sessionStorage.removeItem("risonanze-spotify-state");
    window.setInterval(() => {
      if (!document.hidden && currentUsername) {
        void refreshAccountData().catch(error => spotifySetStatus(error.message));
      }
    }, 30 * 1000);
    spotifyUpdateControls();
    render();
    void restoreSession();
  </script>
</body>
</html>"""


BACKEND = MusicBackend(fernet_key=resolve_fernet_key())


class MusicAppHandler(BaseHTTPRequestHandler):
    def _session_token(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:
            return ""
        morsel = cookie.get("risonanze_session")
        return morsel.value if morsel else ""

    def _current_user(self):
        return BACKEND.user_for_session(self._session_token())

    def _send_json(self, status, payload, cookie_header=None):
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        if cookie_header:
            self.send_header("Set-Cookie", cookie_header)
        self.end_headers()
        self.wfile.write(content)

    def _send_redirect(self, location):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()

    def _session_cookie(self, token, max_age=SESSION_SECONDS):
        secure = "; Secure" if BACKEND.environ.get("RISONANZE_COOKIE_SECURE", "").lower() in ("1", "true", "yes") else ""
        return f"risonanze_session={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}{secure}"

    def _read_json(self, max_length=16_384):
        length = int(self.headers.get("Content-Length", "0"))
        if length < 0 or length > max_length:
            raise ServiceError(413, "Richiesta troppo grande.")
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ServiceError(400, "Richiesta JSON non valida.") from error

    def _require_same_origin(self):
        origin = self.headers.get("Origin")
        if not origin:
            return
        parsed = urlsplit(origin)
        if parsed.netloc.lower() != self.headers.get("Host", "").lower() or parsed.scheme not in ("http", "https"):
            raise ServiceError(403, "Richiesta cross-origin rifiutata.")

    def _require_user(self):
        user = self._current_user()
        if not user:
            raise ServiceError(401, "Accedi per continuare.")
        return user

    def _send_profile_image(self, image_data, mime_type):
        self.send_response(200)
        self.send_header("Content-Type", mime_type)
        self.send_header("Content-Length", str(len(image_data)))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(image_data)

    @staticmethod
    def _avatar_preset_image(preset):
        filename = PROFILE_AVATAR_ASSETS.get(preset)
        asset = ASSET_FILES.get(filename) if filename else None
        if not asset:
            raise ServiceError(404, "Immagine profilo non trovata.")
        try:
            return asset.read_bytes()
        except OSError as error:
            LOGGER.exception("Impossibile leggere l'avatar predefinito %s.", asset.name)
            raise ServiceError(500, "Impossibile caricare l'immagine profilo.") from error

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path.startswith("/assets/"):
            asset = ASSET_FILES.get(parsed.path[len("/assets/"):])
            if not asset:
                self._send_json(404, {"error": "Risorsa non trovata."})
                return
            try:
                content = asset.read_bytes()
            except OSError:
                LOGGER.exception("Impossibile leggere la risorsa grafica %s.", asset.name)
                self._send_json(500, {"error": "Impossibile caricare una risorsa grafica."})
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(content)
            return
        if parsed.path == "/auth/spotify/start":
            try:
                user = self._require_user()
                self._send_redirect(BACKEND.start_spotify_oauth(user["id"]))
            except ServiceError as error:
                self._send_json(error.status, {"error": str(error)})
            return
        if parsed.path == SPOTIFY_REDIRECT_PATH:
            query = parse_qs(parsed.query)
            if query.get("error"):
                self._send_redirect("/?spotify=denied")
                return
            try:
                code = query.get("code", [""])[0]
                state = query.get("state", [""])[0]
                if not code or not state:
                    raise ServiceError(400, "Risposta di autorizzazione Spotify incompleta.")
                user_id = BACKEND.finish_spotify_oauth(code, state)
                try:
                    BACKEND.sync_user(user_id)
                except ServiceError as error:
                    LOGGER.warning("Primo sync Spotify fallito per utente %s: %s", user_id, error)
                    pass
                self._send_redirect("/?spotify=connected")
            except ServiceError as error:
                LOGGER.warning("Autorizzazione Spotify non completata: %s", error)
                self._send_redirect("/?" + urlencode({"spotify": "error", "message": str(error)}))
            return
        member_avatar = re.fullmatch(r"/api/groups/([1-9][0-9]{0,17})/members/([1-9][0-9]{0,17})/avatar", parsed.path)
        if member_avatar:
            user = self._current_user()
            if not user:
                self._send_json(401, {"error": "Accedi per continuare."})
                return
            try:
                avatar = BACKEND.group_member_avatar(
                    user["id"], int(member_avatar.group(1)), int(member_avatar.group(2))
                )
                if not avatar:
                    raise ServiceError(404, "Immagine profilo non trovata.")
                if "preset" in avatar:
                    self._send_profile_image(self._avatar_preset_image(avatar["preset"]), "image/png")
                else:
                    self._send_profile_image(avatar["image"], avatar["mime_type"])
            except ServiceError as error:
                self._send_json(error.status, {"error": str(error)})
            return
        if parsed.path == "/api/profile/avatar":
            user = self._current_user()
            if not user:
                self._send_json(401, {"error": "Accedi per continuare."})
                return
            avatar = BACKEND.profile_avatar(user["id"])
            if avatar:
                self._send_profile_image(*avatar)
                return
            preset = BACKEND.profile_avatar_preset(user["id"])
            if preset:
                try:
                    self._send_profile_image(self._avatar_preset_image(preset), "image/png")
                except ServiceError as error:
                    self._send_json(error.status, {"error": str(error)})
                return
            self._send_json(404, {"error": "Immagine profilo non trovata."})
            return
        if parsed.path == "/api/session":
            user = self._current_user()
            payload = {"authenticated": bool(user)}
            if user:
                payload.update(
                    {
                        "username": user["username"],
                        "has_avatar": (
                            BACKEND.profile_avatar(user["id"]) is not None
                            or BACKEND.profile_avatar_preset(user["id"]) is not None
                        ),
                        "avatar_preset": BACKEND.profile_avatar_preset(user["id"]),
                        "spotify": BACKEND.spotify_status(user["id"]),
                        "spotify_redirect_uri": BACKEND.environ.get("SPOTIFY_REDIRECT_URI", ""),
                        "app_rating": BACKEND.app_rating_summary(user["id"]),
                    }
                )
            self._send_json(200, payload)
            return
        if parsed.path == "/api/tracks/search":
            try:
                self._require_user()
                query = parse_qs(parsed.query).get("q", [""])[0]
                self._send_json(200, {"items": BACKEND.search_tracks(query)})
            except ServiceError as error:
                self._send_json(error.status, {"error": str(error)})
            return
        if parsed.path == "/api/history":
            try:
                user = self._require_user()
                limit = parse_qs(parsed.query).get("limit", ["500"])[0]
                self._send_json(
                    200,
                    {
                        "items": BACKEND.history(user["id"], int(limit)),
                    },
                )
            except (ServiceError, ValueError) as error:
                status = error.status if isinstance(error, ServiceError) else 400
                self._send_json(status, {"error": str(error) or "Limite non valido."})
            return
        if parsed.path == "/api/groups":
            try:
                user = self._require_user()
                self._send_json(200, BACKEND.list_groups(user["id"]))
            except ServiceError as error:
                self._send_json(error.status, {"error": str(error)})
            return
        if parsed.path not in ("/", "/index.html"):
            self._send_json(404, {"error": "Pagina non trovata."})
            return

        content = PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self):
        try:
            self._require_same_origin()
            parsed = urlsplit(self.path)
            payload = self._read_json(2_800_000 if parsed.path == "/api/profile/avatar" else 16_384)
            if parsed.path in ("/api/auth/register", "/api/auth/login"):
                if not isinstance(payload, dict):
                    raise ServiceError(400, "Richiesta non valida.")
                username = payload.get("username", "")
                password = payload.get("password", "")
                if not isinstance(username, str) or not isinstance(password, str):
                    raise ServiceError(400, "Username o password non validi.")
                user = (
                    BACKEND.register(username, password)
                    if parsed.path.endswith("/register")
                    else BACKEND.authenticate(username, password)
                )
                token = BACKEND.create_session(user["id"])
                self._send_json(
                    200,
                    {"username": user["username"]},
                    self._session_cookie(token),
                )
                return
            if parsed.path == "/api/logout":
                BACKEND.delete_session(self._session_token())
                self._send_json(200, {"ok": True}, self._session_cookie("", 0))
                return
            user = self._require_user()
            if parsed.path == "/api/app-rating":
                if not isinstance(payload, dict):
                    raise ServiceError(400, "Richiesta non valida.")
                self._send_json(200, BACKEND.submit_app_rating(user["id"], payload.get("rating")))
                return
            if parsed.path == "/api/profile/avatar":
                if not isinstance(payload, dict):
                    raise ServiceError(400, "Richiesta non valida.")
                if "avatar_preset" in payload:
                    preset = payload["avatar_preset"]
                    if not isinstance(preset, str):
                        raise ServiceError(400, "Seleziona un avatar predefinito valido.")
                    BACKEND.set_profile_avatar_preset(user["id"], preset)
                    self._send_json(200, {"has_avatar": True, "avatar_preset": preset})
                    return
                if payload.get("remove") is True:
                    BACKEND.remove_profile_avatar(user["id"])
                    self._send_json(200, {"has_avatar": False, "avatar_preset": None})
                    return
                mime_type = payload.get("mime_type")
                encoded_image = payload.get("image")
                if not isinstance(mime_type, str) or not isinstance(encoded_image, str):
                    raise ServiceError(400, "Seleziona un'immagine valida.")
                try:
                    image_data = base64.b64decode(encoded_image, validate=True)
                except (binascii.Error, ValueError) as error:
                    raise ServiceError(400, "I dati dell'immagine non sono validi.") from error
                BACKEND.update_profile_avatar(user["id"], mime_type, image_data)
                self._send_json(200, {"has_avatar": True, "avatar_preset": None})
                return
            if parsed.path == "/api/history/manual":
                if not isinstance(payload, dict):
                    raise ServiceError(400, "Richiesta non valida.")
                inserted = BACKEND.add_manual_listen(
                    user["id"],
                    payload.get("track_id"),
                    payload.get("title"),
                    payload.get("artist"),
                    payload.get("artwork"),
                    payload.get("release_year"),
                    payload.get("played_at"),
                    payload.get("album", ""),
                    payload.get("duration_ms"),
                )
                self._send_json(201 if inserted else 200, {"inserted": bool(inserted)})
                return
            if parsed.path == "/api/groups":
                if not isinstance(payload, dict):
                    raise ServiceError(400, "Richiesta non valida.")
                name = payload.get("name", "")
                image_url = payload.get("image_url", "")
                if not isinstance(name, str) or not isinstance(image_url, str):
                    raise ServiceError(400, "I dati del gruppo non sono validi.")
                group_id = BACKEND.create_group(
                    user["id"],
                    name,
                    image_url,
                )
                self._send_json(201, {"id": group_id})
                return
            if parsed.path == "/api/groups/import":
                if not isinstance(payload, dict):
                    raise ServiceError(400, "Richiesta non valida.")
                imported = BACKEND.import_groups(user["id"], payload.get("groups", []))
                self._send_json(200, {"imported": imported})
                return
            if parsed.path == "/api/groups/join":
                if not isinstance(payload, dict):
                    raise ServiceError(400, "Richiesta non valida.")
                group_id = BACKEND.join_group(user["id"], payload.get("code", ""))
                self._send_json(200, {"group_id": group_id})
                return
            leave_match = re.fullmatch(r"/api/groups/([1-9][0-9]{0,17})/leave", parsed.path)
            if leave_match:
                self._send_json(
                    200,
                    BACKEND.leave_group(user["id"], int(leave_match.group(1))),
                )
                return
            invite_match = re.fullmatch(r"/api/groups/(\d+)/invite", parsed.path)
            if invite_match:
                code = BACKEND.create_group_invite(user["id"], int(invite_match.group(1)))
                self._send_json(201, {"code": code})
                return
            vote_match = re.fullmatch(r"/api/groups/(\d+)/votes", parsed.path)
            if vote_match:
                if not isinstance(payload, dict):
                    raise ServiceError(400, "Richiesta non valida.")
                provider = payload.get("provider")
                track_id = payload.get("track_id")
                played_at = payload.get("played_at")
                if not all(isinstance(value, str) and value for value in (provider, track_id, played_at)):
                    raise ServiceError(400, "Brano non valido.")
                BACKEND.rate_group_track(
                    user["id"], int(vote_match.group(1)), provider, track_id, played_at, payload.get("rating")
                )
                self._send_json(200, {"ok": True})
                return
            if parsed.path == "/api/spotify/sync":
                result = BACKEND.sync_user(user["id"])
                self._send_json(200, result)
                return
            if parsed.path == "/api/spotify/disconnect":
                BACKEND.disconnect_spotify(user["id"])
                self._send_json(200, {"ok": True})
                return
            self._send_json(404, {"error": "Endpoint non trovato."})
        except ServiceError as error:
            self._send_json(error.status, {"error": str(error)})
        except (TypeError, ValueError):
            self._send_json(400, {"error": "Richiesta non valida."})

    def log_message(self, _format, *_args):
        del _format, _args
        path = urlsplit(self.path).path
        print("%s - %s %s" % (self.address_string(), self.command, path))


class _WsgiHeaders:
    """Espone le intestazioni WSGI con l'interfaccia .get() usata dal gestore."""

    def __init__(self, environ):
        self._environ = environ

    def get(self, name, default=None):
        key = name.upper().replace("-", "_")
        if key in ("CONTENT_LENGTH", "CONTENT_TYPE"):
            return self._environ.get(key) or default
        return self._environ.get("HTTP_" + key, default)


class _WsgiRequest(MusicAppHandler):
    """Riusa MusicAppHandler senza socket, così l'app gira anche su WSGI (PythonAnywhere, gunicorn...)."""

    def __init__(self, environ):  # noqa: super().__init__ richiederebbe un socket
        query = environ.get("QUERY_STRING", "")
        path = quote(environ.get("PATH_INFO", "/") or "/", safe="/")
        self.path = path + ("?" + query if query else "")
        self.command = environ.get("REQUEST_METHOD", "GET").upper()
        self.headers = _WsgiHeaders(environ)
        self.rfile = environ["wsgi.input"]
        self.wfile = io.BytesIO()
        self.client_address = (environ.get("REMOTE_ADDR", "-"), 0)
        self.status_code = 200
        self.response_headers = []

    def send_response(self, code, message=None):
        self.status_code = int(code)

    def send_header(self, keyword, value):
        self.response_headers.append((keyword, str(value)))

    def end_headers(self):
        pass

    def log_message(self, _format, *_args):
        pass


def application(environ, start_response):
    """Punto d'ingresso WSGI."""
    method = environ.get("REQUEST_METHOD", "GET").upper()
    request = _WsgiRequest(environ)
    try:
        if method in ("GET", "HEAD"):
            request.do_GET()
        elif method == "POST":
            request.do_POST()
        else:
            request._send_json(405, {"error": "Metodo non consentito."})
    except Exception:
        LOGGER.exception("Errore non gestito su %s %s", method, request.path)
        request = _WsgiRequest(environ)
        request._send_json(500, {"error": "Errore interno del server."})
    body = b"" if method == "HEAD" else request.wfile.getvalue()
    status = "%d %s" % (request.status_code, HTTPStatus(request.status_code).phrase)
    start_response(status, request.response_headers)
    return [body]


_SYNC_STATE = {"started": False}


def ensure_background_sync():
    """Avvia (una sola volta per processo) la sincronizzazione Spotify ogni 3 minuti."""
    if _SYNC_STATE["started"] or os.environ.get("RISONANZE_BACKGROUND_SYNC", "1") == "0":
        return
    _SYNC_STATE["started"] = True
    start_background_sync(BACKEND)


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), MusicAppHandler)
    stop_event, sync_thread = start_background_sync(BACKEND)
    print("Risonanze è disponibile su http://%s:%s" % (HOST, PORT))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer arrestato.")
    finally:
        stop_event.set()
        server.server_close()