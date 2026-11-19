/*
 * Copyright © 2021 Intel Corporation
 *
 * Permission is hereby granted, free of charge, to any person obtaining a
 * copy of this software and associated documentation files (the "Software"),
 * to deal in the Software without restriction, including without limitation
 * the rights to use, copy, modify, merge, publish, distribute, sublicense,
 * and/or sell copies of the Software, and to permit persons to whom the
 * Software is furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice (including the next
 * paragraph) shall be included in all copies or substantial portions of the
 * Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL
 * THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
 * FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
 * IN THE SOFTWARE.
 */
#ifndef VK_SEMAPHORE_H
#define VK_SEMAPHORE_H

#include "vk_object.h"
#include "vk_sync.h"

#include "util/u_atomic.h"

#ifdef __cplusplus
extern "C" {
#endif

struct vk_sync;

struct vk_semaphore {
   struct vk_object_base base;

   /** VkSemaphoreTypeCreateInfo::semaphoreType */
   VkSemaphoreType type;

   /* Temporary semaphore state.
    *
    * A semaphore *may* have temporary state.  That state is added to the
    * semaphore by an import operation and is reset back to NULL when the
    * semaphore is reset.  A semaphore with temporary state cannot be signaled
    * because the semaphore must already be signaled before the temporary
    * state can be exported from the semaphore in the other process and
    * imported here.
    */
   struct vk_sync *temporary;

   /** Binary semaphores only: number of signal operations on the permanent
    * payload that have been submitted and not yet consumed by a wait or a
    * SYNC_FD export.  More than one can be outstanding when a later signal
    * waits on a timeline that the consuming wait's batch signals.  Updated
    * atomically: such a signal and wait can come from different threads
    * without any host ordering between them.  Only meaningful while
    * binary_untracked is false.  See vk_device::drop_unsignaled_binary_waits.
    */
   uint32_t binary_signals_pending;

   /** Binary semaphores only: the permanent payload has been imported or
    * exported as a shareable handle, so other semaphores or processes can
    * signal it and binary_signals_pending says nothing.
    */
   bool binary_untracked;

   /** Permanent semaphore state.
    *
    * Every semaphore has some form of permanent state.
    *
    * This field must be last
    */
   alignas(8) struct vk_sync permanent;
};

VK_DEFINE_NONDISP_HANDLE_CASTS(vk_semaphore, base, VkSemaphore,
                               VK_OBJECT_TYPE_SEMAPHORE);

void vk_semaphore_reset_temporary(struct vk_device *device,
                                  struct vk_semaphore *semaphore);

static inline struct vk_sync *
vk_semaphore_get_active_sync(struct vk_semaphore *semaphore)
{
   return semaphore->temporary ? semaphore->temporary : &semaphore->permanent;
}

/* Whether a wait on this semaphore has no signal operation to pair with and
 * vk_device::drop_unsignaled_binary_waits asks for it to be dropped.  Call it
 * before the wait consumes the temporary payload.
 */
bool vk_semaphore_wait_is_unsignaled(const struct vk_device *device,
                                     const struct vk_semaphore *semaphore);

/* vk_semaphore_wait_is_unsignaled(), and warn once per process when it is
 * true.  A queue wait for which this returns true is dropped.
 */
bool vk_semaphore_drop_unsignaled_wait(struct vk_device *device,
                                       struct vk_semaphore *semaphore);

/* Record a queue wait on, or a signal of, the active payload of a binary
 * semaphore.  Only waits on and signals of the permanent payload are
 * counted.
 */
static inline void
vk_semaphore_note_wait(struct vk_semaphore *semaphore)
{
   if (semaphore->type != VK_SEMAPHORE_TYPE_BINARY ||
       semaphore->temporary != NULL)
      return;

   /* Saturating decrement */
   uint32_t n = p_atomic_read(&semaphore->binary_signals_pending);
   while (n > 0) {
      uint32_t prev = p_atomic_cmpxchg(&semaphore->binary_signals_pending,
                                       n, n - 1);
      if (prev == n)
         break;
      n = prev;
   }
}

static inline void
vk_semaphore_note_signal(struct vk_semaphore *semaphore)
{
   if (semaphore->type == VK_SEMAPHORE_TYPE_BINARY &&
       semaphore->temporary == NULL)
      p_atomic_inc(&semaphore->binary_signals_pending);
}

#ifdef __cplusplus
}
#endif

#endif /* VK_SEMAPHORE_H */

