#pragma once

#include <Arduino.h>
#include <U8g2lib.h>

enum ArisExpression {
  EXPR_NEUTRAL = 0,
  EXPR_LISTENING,
  EXPR_THINKING,
  EXPR_HAPPY,
  EXPR_SAD,
  EXPR_CONFUSED,
  EXPR_SURPRISED,
  EXPR_SPEAKING,
  EXPR_ERROR,
  EXPR_SLEEPING
};

inline ArisExpression parseExpressionName(const String& name) {
  String lower = name;
  lower.toLowerCase();
  lower.trim();
  if (lower == "listening") return EXPR_LISTENING;
  if (lower == "thinking")  return EXPR_THINKING;
  if (lower == "happy")     return EXPR_HAPPY;
  if (lower == "sad")       return EXPR_SAD;
  if (lower == "confused")  return EXPR_CONFUSED;
  if (lower == "surprised") return EXPR_SURPRISED;
  if (lower == "speaking")  return EXPR_SPEAKING;
  if (lower == "error")     return EXPR_ERROR;
  if (lower == "sleeping")  return EXPR_SLEEPING;
  return EXPR_NEUTRAL;
}

inline const char* expressionToLabel(ArisExpression expr) {
  switch (expr) {
    case EXPR_LISTENING: return "LISTENING";
    case EXPR_THINKING:  return "THINKING";
    case EXPR_HAPPY:     return "HAPPY";
    case EXPR_SAD:       return "SAD";
    case EXPR_CONFUSED:  return "CONFUSED";
    case EXPR_SURPRISED: return "SURPRISED";
    case EXPR_SPEAKING:  return "SPEAKING";
    case EXPR_ERROR:     return "ERROR";
    case EXPR_SLEEPING:  return "SLEEPING";
    default:             return "IDLE";
  }
}

inline void drawArisFace(
  U8G2& u8g2,
  ArisExpression expr,
  const char* stateLabel,
  bool wifiConnected,
  bool wsConnected,
  unsigned long nowMs
) {
  u8g2.clearBuffer();

  // Top compact status bar (y: 0..10)
  u8g2.setFont(u8g2_font_5x7_tf);
  u8g2.setCursor(2, 8);
  u8g2.print("ARIS");
  u8g2.setCursor(30, 8);
  u8g2.print(stateLabel ? stateLabel : expressionToLabel(expr));
  u8g2.setCursor(92, 8);
  u8g2.print(wifiConnected ? (wsConnected ? "WS:OK" : "WF:OK") : "OFFLN");
  u8g2.drawHLine(0, 10, 128);

  // Blink timing for natural eyes
  bool blinking = false;
  if (expr == EXPR_NEUTRAL || expr == EXPR_HAPPY || expr == EXPR_LISTENING) {
    unsigned long phase = nowMs % 4200UL;
    blinking = (phase > 4020UL);
  }

  // Eye geometry centers
  const int lx = 40;
  const int rx = 88;
  const int ey = 32;

  if (expr == EXPR_SLEEPING || blinking) {
    // Closed curved/flat sleeping eyelids
    u8g2.drawHLine(lx - 12, ey, 24);
    u8g2.drawHLine(lx - 10, ey + 1, 20);
    u8g2.drawHLine(rx - 12, ey, 24);
    u8g2.drawHLine(rx - 10, ey + 1, 20);
    if (expr == EXPR_SLEEPING) {
      int zOff = (int)((nowMs / 350UL) % 3);
      u8g2.setFont(u8g2_font_6x10_tf);
      u8g2.setCursor(108, 22 - zOff * 2);
      u8g2.print("z");
      u8g2.setCursor(116, 18 - zOff * 2);
      u8g2.print("Z");
    }
  } else if (expr == EXPR_ERROR) {
    // X eyes for error
    u8g2.drawLine(lx - 9, ey - 9, lx + 9, ey + 9);
    u8g2.drawLine(lx - 9, ey + 9, lx + 9, ey - 9);
    u8g2.drawLine(rx - 9, ey - 9, rx + 9, ey + 9);
    u8g2.drawLine(rx - 9, ey + 9, rx + 9, ey - 9);
  } else if (expr == EXPR_HAPPY) {
    // Happy upward-arched eyes
    u8g2.drawCircle(lx, ey + 4, 12, U8G2_DRAW_UPPER_LEFT | U8G2_DRAW_UPPER_RIGHT);
    u8g2.drawCircle(lx, ey + 5, 11, U8G2_DRAW_UPPER_LEFT | U8G2_DRAW_UPPER_RIGHT);
    u8g2.drawCircle(rx, ey + 4, 12, U8G2_DRAW_UPPER_LEFT | U8G2_DRAW_UPPER_RIGHT);
    u8g2.drawCircle(rx, ey + 5, 11, U8G2_DRAW_UPPER_LEFT | U8G2_DRAW_UPPER_RIGHT);
  } else if (expr == EXPR_SURPRISED) {
    // Wide round eyes with small centered pupils
    u8g2.drawCircle(lx, ey, 13);
    u8g2.drawCircle(rx, ey, 13);
    u8g2.drawDisc(lx, ey, 4);
    u8g2.drawDisc(rx, ey, 4);
  } else {
    // Standard rounded-box eyes with dynamic pupils
    int eyeH = (expr == EXPR_LISTENING) ? 24 : 20;
    int eyeW = 24;
    int topY = ey - (eyeH / 2);
    u8g2.drawRBox(lx - eyeW / 2, topY, eyeW, eyeH, 6);
    u8g2.drawRBox(rx - eyeW / 2, topY, eyeW, eyeH, 6);

    int pxOff = 0;
    int pyOff = 0;
    if (expr == EXPR_THINKING) {
      pxOff = ((nowMs / 450UL) % 2 == 0) ? -4 : 4;
      pyOff = -3;
    } else if (expr == EXPR_SAD) {
      pyOff = 4;
    } else if (expr == EXPR_CONFUSED) {
      pxOff = 3;
      pyOff = -2;
    }

    // Cutout pupils (black inside white eye box)
    u8g2.setDrawColor(0);
    u8g2.drawDisc(lx + pxOff, ey + pyOff, 4);
    u8g2.drawDisc(rx + pxOff, ey + pyOff, 4);
    u8g2.setDrawColor(1);

    // Optional brows for mood clarity
    if (expr == EXPR_SAD) {
      u8g2.drawLine(lx - 12, topY - 2, lx + 8, topY - 6);
      u8g2.drawLine(rx - 8, topY - 6, rx + 12, topY - 2);
    } else if (expr == EXPR_CONFUSED) {
      u8g2.drawLine(lx - 10, topY - 6, lx + 10, topY - 4);
      u8g2.drawLine(rx - 10, topY - 2, rx + 10, topY - 5);
    }
  }

  // Mouth / Lower expression region (y: 48..60)
  const int mx = 64;
  const int my = 53;
  switch (expr) {
    case EXPR_HAPPY:
      u8g2.drawCircle(mx, my - 4, 10, U8G2_DRAW_LOWER_LEFT | U8G2_DRAW_LOWER_RIGHT);
      break;
    case EXPR_SAD:
    case EXPR_ERROR:
      u8g2.drawCircle(mx, my + 8, 9, U8G2_DRAW_UPPER_LEFT | U8G2_DRAW_UPPER_RIGHT);
      break;
    case EXPR_SURPRISED:
      u8g2.drawCircle(mx, my, 5);
      break;
    case EXPR_SPEAKING: {
      int openH = ((nowMs / 130UL) % 2 == 0) ? 7 : 3;
      u8g2.drawRBox(mx - 10, my - openH / 2, 20, openH, 2);
      break;
    }
    case EXPR_LISTENING: {
      int bar = (int)((nowMs / 160UL) % 4);
      for (int i = -2; i <= 2; i++) {
        int h = (abs(i) == bar % 3) ? 8 : 3;
        u8g2.drawVLine(mx + i * 5, my - h / 2, h);
      }
      break;
    }
    case EXPR_THINKING: {
      int dot = (int)((nowMs / 280UL) % 3);
      for (int i = 0; i < 3; i++) {
        if (i == dot) u8g2.drawDisc(mx - 10 + i * 10, my, 2);
        else u8g2.drawCircle(mx - 10 + i * 10, my, 2);
      }
      break;
    }
    case EXPR_CONFUSED:
      u8g2.drawLine(mx - 10, my + 1, mx - 3, my - 2);
      u8g2.drawLine(mx - 3, my - 2, mx + 4, my + 2);
      u8g2.drawLine(mx + 4, my + 2, mx + 10, my - 1);
      break;
    case EXPR_SLEEPING:
      u8g2.drawHLine(mx - 5, my, 10);
      break;
    default:
      u8g2.drawHLine(mx - 10, my, 20);
      break;
  }

  u8g2.sendBuffer();
}
